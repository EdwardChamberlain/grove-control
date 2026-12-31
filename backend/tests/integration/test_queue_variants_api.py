"""Queueing a job with cross-model alternatives (#671).

One queue item, several sliced files, whichever printer frees up first. The
create endpoint's job is to refuse candidate sets that cannot mean what the user
intends, because after this point the scheduler dispatches to hardware with no
human in the loop.
"""

import json

import pytest
from httpx import AsyncClient
from sqlalchemy import select


async def _enable_auth_with_operators(db_session, *usernames: str):
    from backend.app.core.auth import invalidate_auth_enabled_cache
    from backend.app.models.group import Group
    from backend.app.models.settings import Settings
    from backend.app.models.user import User

    operators = (await db_session.execute(select(Group).where(Group.name == "Operators"))).scalar_one()
    users = [User(username=username, groups=[operators]) for username in usernames]
    db_session.add_all([Settings(key="auth_enabled", value="true"), *users])
    await db_session.commit()
    for user in users:
        await db_session.refresh(user)
    invalidate_auth_enabled_cache()
    return users


async def _make_api_key(db_session, *, owner_id: int | None) -> str:
    from backend.app.core.auth import generate_api_key
    from backend.app.models.api_key import APIKey

    full_key, key_hash, key_prefix = generate_api_key()
    db_session.add(
        APIKey(
            name="queue variants key",
            key_hash=key_hash,
            key_prefix=key_prefix,
            user_id=owner_id,
            can_queue=True,
        )
    )
    await db_session.commit()
    return full_key


@pytest.fixture
async def sliced_file_factory(db_session):
    _counter = [0]

    async def _create(model: str | None = "H2S", **kwargs):
        from backend.app.models.library import LibraryFile

        _counter[0] += 1
        defaults = {
            "filename": f"job_{_counter[0]}.gcode.3mf",
            "file_path": f"/test/job_{_counter[0]}.gcode.3mf",
            "file_size": 100,
            "file_type": "gcode.3mf",
            "file_metadata": {"sliced_for_model": model} if model else {},
        }
        defaults.update(kwargs)
        f = LibraryFile(**defaults)
        db_session.add(f)
        await db_session.commit()
        await db_session.refresh(f)
        return f

    return _create


async def _queue_variants(client: AsyncClient, *file_ids: int, **extra):
    payload = {"variants": [{"library_file_id": fid} for fid in file_ids]}
    payload.update(extra)
    return await client.post("/api/v1/queue/", json=payload)


async def _variants_of(db_session, item_id: int):
    from backend.app.models.print_queue import PrintQueueVariant

    rows = (
        (
            await db_session.execute(
                select(PrintQueueVariant)
                .where(PrintQueueVariant.queue_item_id == item_id)
                .order_by(PrintQueueVariant.position)
            )
        )
        .scalars()
        .all()
    )
    return rows


def _write_plates_3mf(path, plates: dict[int, tuple[int, ...]] | None = None):
    """A 3MF whose plate N uses the given slots (default: plate 1 uses 1-2, plate 2 uses 2-3)."""
    import zipfile

    plates = plates or {1: (1, 2), 2: (2, 3)}
    body = "".join(
        f'<plate><metadata key="index" value="{index}"/>'
        + "".join(f'<filament id="{s}" type="PLA" color="#00000{s}" used_g="5" tray_info_idx=""/>' for s in slots)
        + "</plate>"
        for index, slots in plates.items()
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Metadata/slice_info.config", f"<config>{body}</config>")
    return path


class TestQueueWithVariants:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_creates_one_item_with_a_candidate_per_file(
        self, async_client, db_session, sliced_file_factory, printer_factory
    ):
        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")

        r = await _queue_variants(async_client, h2s.id, h2c.id)
        assert r.status_code == 200
        item_id = r.json()["id"]

        variants = await _variants_of(db_session, item_id)
        assert [v.target_model for v in variants] == ["H2S", "H2C"]
        assert [v.position for v in variants] == [0, 1]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_owned_api_key_uses_owner_for_variant_access_and_queue_ownership(
        self,
        async_client,
        db_session,
        sliced_file_factory,
        printer_factory,
    ):
        from backend.app.models.print_queue import PrintQueueItem

        owner, other = await _enable_auth_with_operators(db_session, "variant-key-owner", "variant-key-other")
        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        own_h2s = await sliced_file_factory("H2S", created_by_id=owner.id)
        own_h2c = await sliced_file_factory("H2C", created_by_id=owner.id)
        foreign_h2c = await sliced_file_factory("H2C", created_by_id=other.id)
        full_key = await _make_api_key(db_session, owner_id=owner.id)
        headers = {"X-API-Key": full_key}

        allowed = await async_client.post(
            "/api/v1/queue/",
            headers=headers,
            json={
                "variants": [
                    {"library_file_id": own_h2s.id},
                    {"library_file_id": own_h2c.id},
                ]
            },
        )
        assert allowed.status_code == 200, allowed.text
        item = (
            await db_session.execute(select(PrintQueueItem).where(PrintQueueItem.id == allowed.json()["id"]))
        ).scalar_one()
        assert item.created_by_id == owner.id

        denied = await async_client.post(
            "/api/v1/queue/",
            headers=headers,
            json={
                "variants": [
                    {"library_file_id": own_h2s.id},
                    {"library_file_id": foreign_h2c.id},
                ]
            },
        )
        assert denied.status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_ownerless_api_key_cannot_create_variant_queue_item(
        self,
        async_client,
        db_session,
        sliced_file_factory,
        printer_factory,
    ):
        await _enable_auth_with_operators(db_session, "variant-key-user")
        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")
        full_key = await _make_api_key(db_session, owner_id=None)

        response = await async_client.post(
            "/api/v1/queue/",
            headers={"X-API-Key": full_key},
            json={
                "variants": [
                    {"library_file_id": h2s.id},
                    {"library_file_id": h2c.id},
                ]
            },
        )
        assert response.status_code == 403
        assert "owner" in response.json()["detail"].lower()

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_each_candidate_keeps_only_its_plates_overrides(
        self, async_client, db_session, sliced_file_factory, printer_factory, tmp_path
    ):
        """A shared override list is narrowed to each candidate's own plate (#464)."""
        import zipfile

        await printer_factory(model="H2S")
        source = tmp_path / "plates.gcode.3mf"
        with zipfile.ZipFile(source, "w") as zf:
            zf.writestr(
                "Metadata/slice_info.config",
                "<config>"
                '<plate><metadata key="index" value="1"/>'
                '<filament id="1" type="PLA" color="#FF0000" used_g="5" tray_info_idx=""/></plate>'
                '<plate><metadata key="index" value="2"/>'
                '<filament id="2" type="PLA" color="#00FF00" used_g="5" tray_info_idx=""/></plate>'
                "</config>",
            )
        f = await sliced_file_factory("H2S", file_path=str(source))
        shared = [{"slot_id": i, "type": "PLA", "color": "#123456"} for i in (1, 2)]

        r = await async_client.post(
            "/api/v1/queue/",
            json={"variants": [{"library_file_id": f.id, "plate_id": 2, "filament_overrides": shared}]},
        )

        assert r.status_code == 200
        (variant,) = await _variants_of(db_session, r.json()["id"])
        assert [o["slot_id"] for o in json.loads(variant.filament_overrides)] == [2]

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize(
        ("override", "status", "message"),
        [
            ({"pinned_tray_id": -5}, 400, "pinned_tray_id must be a non-negative integer"),
            ({"force_color_match": "no"}, 400, "force_color_match must be a boolean"),
            ({"force_series_match": 1}, 400, "force_series_match must be a boolean"),
            ({"type": "PETG"}, 400, "cannot change material family from PLA to PETG"),
            ({"slot_id": 9}, 400, "unknown sliced filament slot(s): 9"),
            ({"slot_id": 0}, 422, None),
            ({"color_name": "Red"}, 422, "`color_name`"),
        ],
    )
    async def test_variant_overrides_are_validated_like_a_single_file(
        self, async_client, db_session, sliced_file_factory, printer_factory, tmp_path, override, status, message
    ):
        """The candidate path used to store client overrides verbatim."""
        from backend.app.models.print_queue import PrintQueueItem

        await printer_factory(model="H2S")
        f = await sliced_file_factory("H2S", file_path=str(_write_plates_3mf(tmp_path / "v.gcode.3mf")))
        slot = {"slot_id": 1, "type": "PLA", "color": "#FF0000"} | override

        r = await async_client.post(
            "/api/v1/queue/", json={"variants": [{"library_file_id": f.id, "filament_overrides": [slot]}]}
        )

        assert r.status_code == status, r.text
        if message:
            detail = r.json()["detail"]
            assert message in (detail if isinstance(detail, str) else detail[0]["msg"])
        assert (await db_session.execute(select(PrintQueueItem))).scalars().all() == []

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_a_valid_variant_stores_the_normalised_overrides(
        self, async_client, db_session, sliced_file_factory, printer_factory, tmp_path
    ):
        await printer_factory(model="H2S")
        f = await sliced_file_factory("H2S", file_path=str(_write_plates_3mf(tmp_path / "v.gcode.3mf")))

        r = await async_client.post(
            "/api/v1/queue/",
            json={
                "variants": [
                    {
                        "library_file_id": f.id,
                        "plate_id": 1,
                        "filament_overrides": [
                            {"slot_id": 1, "type": "PLA", "color": "#123456", "pinned_tray_id": 4},
                        ],
                    }
                ]
            },
        )

        assert r.status_code == 200, r.text
        (variant,) = await _variants_of(db_session, r.json()["id"])
        assert json.loads(variant.filament_overrides) == [
            {
                "slot_id": 1,
                "type": "PLA",
                "color": "#123456",
                "force_color_match": True,
                "force_series_match": True,
                "pinned_tray_id": 4,
            },
            # The plate's other slot is filled in from the file, as on a single-file create.
            {
                "slot_id": 2,
                "type": "PLA",
                "color": "#000002",
                "force_color_match": True,
                "force_series_match": True,
            },
        ]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_the_item_holds_no_file_of_its_own(
        self, async_client, db_session, sliced_file_factory, printer_factory
    ):
        """library_file_id is ON DELETE CASCADE. Pointing it at one candidate
        would mean deleting that single alternative destroys the whole job."""
        from backend.app.models.print_queue import PrintQueueItem

        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")

        item_id = (await _queue_variants(async_client, h2s.id, h2c.id)).json()["id"]
        item = (await db_session.execute(select(PrintQueueItem).where(PrintQueueItem.id == item_id))).scalar_one()
        assert item.library_file_id is None
        assert item.archive_id is None
        assert item.target_model == "H2S", "mirrors the first candidate so the card has a label"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_deleting_one_candidate_leaves_the_job_and_its_sibling(
        self, async_client, db_session, sliced_file_factory, printer_factory
    ):
        from backend.app.models.print_queue import PrintQueueItem

        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")
        item_id = (await _queue_variants(async_client, h2s.id, h2c.id)).json()["id"]

        # Trash, then permanently delete — the only path that actually removes
        # the row. SQLite has PRAGMA foreign_keys off, so nothing cleans the
        # candidate up on its own.
        assert (await async_client.delete(f"/api/v1/library/files/{h2s.id}")).status_code == 200
        assert (await async_client.delete(f"/api/v1/library/trash/{h2s.id}")).status_code == 200

        item = (
            await db_session.execute(select(PrintQueueItem).where(PrintQueueItem.id == item_id))
        ).scalar_one_or_none()
        assert item is not None, "the job survives losing one alternative"
        remaining = await _variants_of(db_session, item_id)
        assert [v.target_model for v in remaining] == ["H2C"], "no row left pointing at a deleted file"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_rejects_a_specific_printer(self, async_client, sliced_file_factory, printer_factory):
        """Naming a printer defeats the entire purpose of offering alternatives."""
        printer = await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")

        r = await _queue_variants(async_client, h2s.id, h2c.id, printer_id=printer.id)
        assert r.status_code == 400
        assert "printer_id" in r.json()["detail"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_rejects_a_file_alongside_the_variants(self, async_client, sliced_file_factory, printer_factory):
        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")
        other = await sliced_file_factory("H2D")

        r = await _queue_variants(async_client, h2s.id, h2c.id, library_file_id=other.id)
        assert r.status_code == 400

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_rejects_two_candidates_for_the_same_printer(
        self, async_client, sliced_file_factory, printer_factory
    ):
        await printer_factory(model="H2S")
        a = await sliced_file_factory("H2S")
        b = await sliced_file_factory("H2S")

        r = await _queue_variants(async_client, a.id, b.id)
        assert r.status_code == 400
        assert "different printers" in r.json()["detail"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_rejects_the_same_file_twice(self, async_client, sliced_file_factory, printer_factory):
        await printer_factory(model="H2S")
        f = await sliced_file_factory("H2S")

        r = await _queue_variants(async_client, f.id, f.id)
        assert r.status_code == 400

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_cross_model_gate_applies_to_every_candidate(
        self, async_client, sliced_file_factory, printer_factory
    ):
        """A set is only as safe as its worst member."""
        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        good = await sliced_file_factory("H2S")
        # Declares X1C but is offered as an H2C candidate.
        bad = await sliced_file_factory("X1C")

        r = await async_client.post(
            "/api/v1/queue/",
            json={
                "variants": [
                    {"library_file_id": good.id},
                    {"library_file_id": bad.id, "target_model": "H2C"},
                ]
            },
        )
        assert r.status_code == 400
        assert "sliced for X1C" in r.json()["detail"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_one_candidate_without_a_printer_is_allowed(
        self, async_client, db_session, sliced_file_factory, printer_factory
    ):
        """Slicing for the H2C before the H2C arrives is reasonable. Refusing the
        whole queue action over it would be worse than that candidate simply
        never matching."""
        await printer_factory(model="H2S")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")

        r = await _queue_variants(async_client, h2s.id, h2c.id)
        assert r.status_code == 200
        assert len(await _variants_of(db_session, r.json()["id"])) == 2

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_rejected_when_no_candidate_has_a_printer(self, async_client, sliced_file_factory):
        """Nothing in the set can ever run — that is a job that waits forever."""
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")

        r = await _queue_variants(async_client, h2s.id, h2c.id)
        assert r.status_code == 400
        assert "No active printers" in r.json()["detail"]

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_assigning_a_printer_is_refused(self, async_client, db_session, sliced_file_factory, printer_factory):
        """The edit dialog offers a printer picker for every queue item. Taking it
        would leave a row with variants AND a printer_id — and the fixed-printer
        branch of the scheduler wins that race, dispatching a row whose
        library_file_id is still null."""
        printer = await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")
        item_id = (await _queue_variants(async_client, h2s.id, h2c.id)).json()["id"]

        r = await async_client.patch(f"/api/v1/queue/{item_id}", json={"printer_id": printer.id})
        assert r.status_code == 400
        assert "alternatives" in r.json()["detail"]

        assert len(await _variants_of(db_session, item_id)) == 2, "the alternatives survive the refusal"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_narrowing_to_one_model_is_refused(self, async_client, sliced_file_factory, printer_factory):
        """Saving "Any H2C" over a two-candidate job would silently discard the
        H2S alternative the user deliberately queued."""
        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")
        item_id = (await _queue_variants(async_client, h2s.id, h2c.id)).json()["id"]

        r = await async_client.patch(f"/api/v1/queue/{item_id}", json={"target_model": "H2C"})
        assert r.status_code == 400

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_resending_the_unchanged_model_is_allowed(self, async_client, sliced_file_factory, printer_factory):
        """The edit dialog re-sends target_model on every save, so an unchanged
        value must not block editing the schedule or print options."""
        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")
        created = (await _queue_variants(async_client, h2s.id, h2c.id)).json()

        r = await async_client.patch(
            f"/api/v1/queue/{created['id']}",
            json={"target_model": created["target_model"], "timelapse": True},
        )
        assert r.status_code == 200
        assert r.json()["timelapse"] is True
        assert len(r.json()["variants"]) == 2, "the response still carries the alternatives"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_quantity_gives_each_copy_its_own_candidates(
        self, async_client, db_session, sliced_file_factory, printer_factory
    ):
        """Attempt counts are per-item, and two copies must be free to land on
        different printers."""
        from backend.app.models.print_queue import PrintQueueItem, PrintQueueVariant

        await printer_factory(model="H2S")
        await printer_factory(model="H2C")
        h2s = await sliced_file_factory("H2S")
        h2c = await sliced_file_factory("H2C")

        r = await _queue_variants(async_client, h2s.id, h2c.id, quantity=3)
        assert r.status_code == 200

        item_ids = (await db_session.execute(select(PrintQueueItem.id))).scalars().all()
        assert len(item_ids) == 3
        total = (await db_session.execute(select(PrintQueueVariant))).scalars().all()
        assert len(total) == 6


class TestPerSlotSettingsSurviveNarrowing:
    """Match flags and pins on a slot two plates share (plate 1 uses slots 1-2, plate 2 uses 2-3)."""

    @staticmethod
    def _slot(slot_id, **extra):
        return {"slot_id": slot_id, "type": "PLA", "color": f"#11111{slot_id}"} | extra

    @pytest.mark.asyncio
    @pytest.mark.integration
    @pytest.mark.parametrize("route", ["create", "update", "plate_change", "variants"])
    async def test_shared_slot_keeps_its_flags_and_pin_only_where_the_pin_is_defined(
        self, route, async_client, db_session, sliced_file_factory, printer_factory, tmp_path
    ):
        printer = await printer_factory(model="H2S")
        f = await sliced_file_factory("H2S", file_path=str(_write_plates_3mf(tmp_path / "shared.gcode.3mf")))
        off = {"force_color_match": False, "force_series_match": False}
        # Slot 1 is plate-1 only and pinned: it must not leak onto plate 2. Slot 2 is shared.
        shared_list = [self._slot(1, pinned_tray_id=4), self._slot(2, pinned_tray_id=5, **off), self._slot(3)]
        base = {"printer_id": printer.id, "library_file_id": f.id}

        if route == "create":
            r = await async_client.post(
                "/api/v1/queue/", json={**base, "plate_id": 2, "filament_overrides": shared_list}
            )
            stored = r.json()["filament_overrides"]
        elif route == "update":
            created = await async_client.post("/api/v1/queue/", json={**base, "plate_id": 2})
            r = await async_client.patch(
                f"/api/v1/queue/{created.json()['id']}", json={"filament_overrides": shared_list}
            )
            stored = r.json()["filament_overrides"]
        elif route == "plate_change":
            created = await async_client.post(
                "/api/v1/queue/",
                json={**base, "plate_id": 1, "filament_overrides": shared_list[:2]},
            )
            assert created.status_code == 200, created.text
            r = await async_client.patch(f"/api/v1/queue/{created.json()['id']}", json={"plate_id": 2})
            stored = r.json()["filament_overrides"]
        else:
            r = await async_client.post(
                "/api/v1/queue/",
                json={"variants": [{"library_file_id": f.id, "plate_id": 2, "filament_overrides": shared_list}]},
            )
            assert r.status_code == 200, r.text
            (variant,) = await _variants_of(db_session, r.json()["id"])
            stored = json.loads(variant.filament_overrides)

        assert r.status_code == 200, r.text
        by_slot = {o["slot_id"]: o for o in stored}
        assert set(by_slot) == {2, 3}, "the plate-1-only slot, pin included, is dropped"
        assert by_slot[2]["force_color_match"] is False
        assert by_slot[2]["force_series_match"] is False
        if route == "plate_change":
            assert "pinned_tray_id" not in by_slot[2], "pins are tray-specific and not carried to a new plate"
            assert by_slot[3]["force_color_match"] is True
        else:
            assert by_slot[2]["pinned_tray_id"] == 5
