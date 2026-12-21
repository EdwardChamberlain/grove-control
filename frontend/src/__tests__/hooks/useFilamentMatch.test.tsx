/**
 * Tests for the client of the backend filament matcher: the request it builds,
 * the debounced preview hook and the tray each slot gets. Which tray a
 * slot gets is decided by the backend (tests/unit/services/test_filament_matcher.py).
 */

import { describe, it, expect, afterEach } from 'vitest';
import { renderHook, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import { type ReactNode } from 'react';
import { server } from '../mocks/server';
import {
  buildMatchRequest,
  buildMatchSlots,
  useFilamentMatch,
  useFilamentMatches,
  type FilamentMatchInput,
} from '../../hooks/useFilamentMatch';

function makeWrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

afterEach(() => {
  cleanup();
});

/** A tray as the backend names it in a preview response. */
const tray = (id: number, label: string) => ({
  global_tray_id: id, label, series: '', colour_name: '', color: '#FFFFFF', tray_info_idx: '', extruder_id: null,
});

/** A preview response in which every listed slot uses the given tray. */
const previewWith = (...trayIds: number[]) => ({
  slots: trayIds.map((id, index) => ({
    slot_id: index + 1,
    tray: { ...tray(id, 'PLA'), color: '#FFFFFF', tray_info_idx: 'GFA00' },
    eligible_trays: [tray(id, 'PLA')],
  })),
  ams_mapping: trayIds,
});
const trayOf = (result: { trayBySlot: Map<number, { global_tray_id: number } | null> }) =>
  result.trayBySlot.get(1)?.global_tray_id;

describe('buildMatchRequest', () => {
  const slots = [{ slot_id: 1, force_color_match: true, force_series_match: true }];

  it('names the printer, the archive and the plate', () => {
    expect(buildMatchRequest(3, { archiveId: 7, plateId: 2 }, slots)).toEqual({
      printer_id: 3,
      archive_id: 7,
      plate_id: 2,
      slots,
    });
  });

  it('names a library file when there is no archive, and leaves out an unset plate', () => {
    expect(buildMatchRequest(3, { archiveId: null, libraryFileId: 9, plateId: null }, slots)).toEqual({
      printer_id: 3,
      library_file_id: 9,
      slots,
    });
  });

  it('asks nothing without a printer, a source file or any slot', () => {
    expect(buildMatchRequest(null, { archiveId: 7 }, slots)).toBeNull();
    expect(buildMatchRequest(3, {}, slots)).toBeNull();
    expect(buildMatchRequest(3, { archiveId: 7 }, [])).toBeNull();
  });
});

describe('buildMatchSlots', () => {
  it('sends each slot\'s own checks', () => {
    const checks = (slotId: number) => (slotId === 1 ? { series: true, color: false } : { series: false, color: true });
    expect(buildMatchSlots([{ slot_id: 1 }, { slot_id: 2 }], checks, {})).toEqual([
      { slot_id: 1, force_series_match: true, force_color_match: false },
      { slot_id: 2, force_series_match: false, force_color_match: true },
    ]);
  });

  it('sends a manual pick as the pinned tray together with the slot\'s real checks', () => {
    // The backend always honours a pin, so the checks are not touched.
    const checks = (slotId: number) => (slotId === 2 ? { series: false, color: true } : { series: true, color: true });
    expect(buildMatchSlots([{ slot_id: 1 }, { slot_id: 2 }], checks, { 2: 5 })).toEqual([
      { slot_id: 1, force_series_match: true, force_color_match: true },
      { slot_id: 2, force_series_match: false, force_color_match: true, pinned_tray_id: 5 },
    ]);
  });
});

describe('useFilamentMatch', () => {
  const request = buildMatchRequest(
    1,
    { archiveId: 5 },
    [{ slot_id: 1, force_color_match: true, force_series_match: true }],
  );
  const response = {
    slots: [{
      slot_id: 1,
      tray: {
        global_tray_id: 2, label: 'Bambu PLA Matte Ivory White', series: 'Bambu PLA Matte', colour_name: 'Ivory White',
        color: '#FFFFF0', tray_info_idx: 'GFA01', extruder_id: null,
      },
      eligible_trays: [tray(2, 'Bambu PLA Matte Ivory White'), tray(3, 'Bambu PLA Basic Jade White')],
    }],
    ams_mapping: [2],
  };

  it('returns the tray per slot from the backend preview', async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        bodies.push(await req.json());
        return HttpResponse.json(response);
      }),
    );
    const { result } = renderHook(() => useFilamentMatch({ id: 1, request }), { wrapper: makeWrapper() });

    await waitFor(() => expect(trayOf(result.current)).toBe(2));
    expect(result.current.trayBySlot.get(1)?.label).toBe('Bambu PLA Matte Ivory White');
    expect(result.current.trayBySlot.get(1)?.colour_name).toBe('Ivory White');
    expect(bodies).toEqual([request]);
  });

  it('returns the trays a pin may offer per slot, as the backend listed them', async () => {
    server.use(http.post('/api/v1/queue/filament-match', () => HttpResponse.json(response)));
    const { result } = renderHook(() => useFilamentMatch({ id: 1, request }), { wrapper: makeWrapper() });

    await waitFor(() => expect(result.current.eligibleBySlot.has(1)).toBe(true));
    expect(result.current.eligibleBySlot.get(1)?.map((t) => t.global_tray_id)).toEqual([2, 3]);
  });

  it('keeps the last eligible trays while the next answer loads, so a picker does not empty on every pick', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    let calls = 0;
    server.use(
      http.post('/api/v1/queue/filament-match', async () => {
        calls += 1;
        if (calls > 1) await gate;
        return HttpResponse.json(response);
      }),
    );
    const { result, rerender } = renderHook(({ statusKey }) => useFilamentMatch({ id: 1, request, statusKey }), {
      wrapper: makeWrapper(),
      initialProps: { statusKey: 'a' },
    });
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)).toHaveLength(2));

    rerender({ statusKey: 'b' });
    await waitFor(() => expect(calls).toBe(2));
    // The new answer has not arrived: the old trays stay, so the preview does not blank.
    expect(trayOf(result.current)).toBe(2);
    expect(result.current.eligibleBySlot.get(1)).toHaveLength(2);
    release();
  });

  it('keeps each slot\'s last tray while a Match Series toggle refetches, then shows the new answer', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const withSeries = (series: boolean): FilamentMatchInput => ({
      id: 1,
      request: buildMatchRequest(1, { archiveId: 5 }, [
        { slot_id: 1, force_color_match: true, force_series_match: series },
      ]),
    });
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        const body = (await req.json()) as { slots: Array<{ force_series_match: boolean }> };
        if (!body.slots[0].force_series_match) {
          await gate;
          return HttpResponse.json(previewWith(7));
        }
        return HttpResponse.json(response);
      }),
    );
    const { result, rerender } = renderHook(({ input }) => useFilamentMatch(input), {
      wrapper: makeWrapper(),
      initialProps: { input: withSeries(true) },
    });
    await waitFor(() => expect(trayOf(result.current)).toBe(2));

    rerender({ input: withSeries(false) });
    await waitFor(() => expect(result.current.isLoading).toBe(true));
    expect(trayOf(result.current)).toBe(2);
    release();
    await waitFor(() => expect(trayOf(result.current)).toBe(7));
  });

  it('shows no old tray when the refetch for the same job fails', async () => {
    let fail = false;
    server.use(
      http.post('/api/v1/queue/filament-match', () =>
        fail ? HttpResponse.json({ detail: 'no' }, { status: 409 }) : HttpResponse.json(response)),
    );
    const { result, rerender } = renderHook(({ statusKey }) => useFilamentMatch({ id: 1, request, statusKey }), {
      wrapper: makeWrapper(),
      initialProps: { statusKey: 'a' },
    });
    await waitFor(() => expect(trayOf(result.current)).toBe(2));

    fail = true;
    rerender({ statusKey: 'b' });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.trayBySlot.size).toBe(0);
  });

  it('clears the trays when there is no longer a request', async () => {
    server.use(http.post('/api/v1/queue/filament-match', () => HttpResponse.json(response)));
    const { result, rerender } = renderHook(({ input }) => useFilamentMatch(input), {
      wrapper: makeWrapper(),
      initialProps: { input: { id: 1, request } as FilamentMatchInput },
    });
    await waitFor(() => expect(trayOf(result.current)).toBe(2));

    rerender({ input: { id: 1, request: null } });
    await waitFor(() => expect(result.current.trayBySlot.size).toBe(0));
  });

  it('does not carry the eligible trays over to another plate while its answer loads', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const slots = [{ slot_id: 1, force_color_match: true, force_series_match: true }];
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        const body = (await req.json()) as { plate_id?: number };
        if (body.plate_id === 2) await gate;
        return HttpResponse.json(body.plate_id === 2 ? previewWith(9) : response);
      }),
    );
    const onPlate = (plate: number): FilamentMatchInput => ({
      id: 1,
      request: buildMatchRequest(1, { archiveId: 5, plateId: plate }, slots),
    });
    const { result, rerender } = renderHook(({ input }) => useFilamentMatch(input), {
      wrapper: makeWrapper(),
      initialProps: { input: onPlate(1) },
    });
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)).toHaveLength(2));

    rerender({ input: onPlate(2) });
    await new Promise((resolve) => setTimeout(resolve, 450));
    // Plate 2 has not answered: plate 1's trays are not offered for its slot 1.
    expect(result.current.eligibleBySlot.size).toBe(0);
    expect(result.current.trayBySlot.size).toBe(0);
    release();
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)?.map((t) => t.global_tray_id)).toEqual([9]));
  });

  it('clears the eligible trays when there is no longer a request', async () => {
    server.use(http.post('/api/v1/queue/filament-match', () => HttpResponse.json(response)));
    const { result, rerender } = renderHook(({ input }) => useFilamentMatch(input), {
      wrapper: makeWrapper(),
      initialProps: { input: { id: 1, request } as FilamentMatchInput },
    });
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)).toHaveLength(2));

    rerender({ input: { id: 1, request: null } });
    await waitFor(() => expect(result.current.eligibleBySlot.size).toBe(0));
    // And they do not come back from the cache when the request does.
    rerender({ input: { id: 1, request: null } });
    expect(result.current.eligibleBySlot.size).toBe(0);
  });

  it('does not bring the old eligible trays back when the request returns after a null one', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    let calls = 0;
    server.use(
      http.post('/api/v1/queue/filament-match', async () => {
        calls += 1;
        if (calls > 1) await gate;
        return HttpResponse.json(calls > 1 ? previewWith(9) : response);
      }),
    );
    const { result, rerender } = renderHook(({ input }) => useFilamentMatch(input), {
      wrapper: makeWrapper(),
      initialProps: { input: { id: 1, request } as FilamentMatchInput },
    });
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)).toHaveLength(2));

    rerender({ input: { id: 1, request: null } });
    await waitFor(() => expect(result.current.eligibleBySlot.size).toBe(0));
    rerender({ input: { id: 1, request } });
    await waitFor(() => expect(calls).toBe(2));
    // The same job is back but has not answered: the old list is not offered.
    expect(result.current.eligibleBySlot.size).toBe(0);
    release();
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)?.map((t) => t.global_tray_id)).toEqual([9]));
  });

  it('does not show the old eligible trays for different slot ids of the same file and plate', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const withSlots = (ids: number[]): FilamentMatchInput => ({
      id: 1,
      request: buildMatchRequest(
        1, { archiveId: 5, plateId: 1 },
        ids.map((slot_id) => ({ slot_id, force_color_match: true, force_series_match: true })),
      ),
    });
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        const body = (await req.json()) as { slots: Array<{ slot_id: number }> };
        if (body.slots.length === 2) await gate;
        return HttpResponse.json(response);
      }),
    );
    const { result, rerender } = renderHook(({ input }) => useFilamentMatch(input), {
      wrapper: makeWrapper(),
      initialProps: { input: withSlots([1]) },
    });
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)).toHaveLength(2));

    rerender({ input: withSlots([1, 2]) });  // re-sliced: another set of slots
    await new Promise((resolve) => setTimeout(resolve, 450));
    expect(result.current.eligibleBySlot.size).toBe(0);
    release();
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)).toHaveLength(2));
  });

  it('drops the eligible trays when the preview fails', async () => {
    let fail = false;
    server.use(
      http.post('/api/v1/queue/filament-match', () =>
        fail ? HttpResponse.json({ detail: 'no' }, { status: 409 }) : HttpResponse.json(response)),
    );
    const { result, rerender } = renderHook(({ statusKey }) => useFilamentMatch({ id: 1, request, statusKey }), {
      wrapper: makeWrapper(),
      initialProps: { statusKey: 'a' },
    });
    await waitFor(() => expect(result.current.eligibleBySlot.get(1)).toHaveLength(2));

    fail = true;
    rerender({ statusKey: 'b' });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.eligibleBySlot.size).toBe(0);
  });

  it('keeps a slot with no passing tray as null', async () => {
    server.use(
      http.post('/api/v1/queue/filament-match', () =>
        HttpResponse.json({ slots: [{ slot_id: 1, tray: null, eligible_trays: [] }], ams_mapping: [-1] })),
    );
    const { result } = renderHook(() => useFilamentMatch({ id: 1, request }), { wrapper: makeWrapper() });

    await waitFor(() => expect(result.current.trayBySlot.has(1)).toBe(true));
    expect(result.current.trayBySlot.get(1)).toBeNull();
  });

  it('makes no request without one to ask', async () => {
    let calls = 0;
    server.use(http.post('/api/v1/queue/filament-match', () => { calls += 1; return HttpResponse.json(response); }));
    const { result } = renderHook(() => useFilamentMatch({ id: 1, request: null }), { wrapper: makeWrapper() });

    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(calls).toBe(0);
    expect(result.current.trayBySlot.size).toBe(0);
    expect(result.current.eligibleBySlot.size).toBe(0);
  });

  it('reports an error and no tray when the preview fails', async () => {
    server.use(http.post('/api/v1/queue/filament-match', () => HttpResponse.json({ detail: 'no' }, { status: 409 })));
    const { result } = renderHook(() => useFilamentMatch({ id: 1, request }), { wrapper: makeWrapper() });

    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.trayBySlot.size).toBe(0);
  });

  it('waits for a burst of changes to settle before asking again', async () => {
    const bodies: Array<{ slots: Array<{ force_series_match: boolean }> }> = [];
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        bodies.push((await req.json()) as (typeof bodies)[number]);
        return HttpResponse.json(response);
      }),
    );
    const withSeries = (series: boolean): FilamentMatchInput => ({
      id: 1,
      request: buildMatchRequest(1, { archiveId: 5 }, [
        { slot_id: 1, force_color_match: true, force_series_match: series },
      ]),
    });
    const { result, rerender } = renderHook(({ input }) => useFilamentMatch(input), {
      wrapper: makeWrapper(),
      initialProps: { input: withSeries(true) },
    });
    await waitFor(() => expect(bodies).toHaveLength(1));

    // Flip the box quickly several times; only the last state is asked about.
    rerender({ input: withSeries(false) });
    rerender({ input: withSeries(true) });
    rerender({ input: withSeries(false) });
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1].slots[0].force_series_match).toBe(false);
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(bodies).toHaveLength(2);
    expect(trayOf(result.current)).toBe(2);
  });

  it('asks again when the printer\'s loaded trays change', async () => {
    let calls = 0;
    server.use(http.post('/api/v1/queue/filament-match', () => { calls += 1; return HttpResponse.json(response); }));
    const { rerender } = renderHook(({ statusKey }) => useFilamentMatch({ id: 1, request, statusKey }), {
      wrapper: makeWrapper(),
      initialProps: { statusKey: 'a' },
    });
    await waitFor(() => expect(calls).toBe(1));

    rerender({ statusKey: 'b' });
    await waitFor(() => expect(calls).toBe(2));
  });
});

describe('useFilamentMatches', () => {
  it('does not show a printer\'s old eligible trays when it leaves the list and returns with the same job', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    let printer2Calls = 0;
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        const body = (await req.json()) as { printer_id: number };
        if (body.printer_id === 2) {
          printer2Calls += 1;
          if (printer2Calls > 1) await gate;
        }
        return HttpResponse.json(previewWith(2));
      }),
    );
    const slots = [{ slot_id: 1, force_color_match: true, force_series_match: true }];
    const input = (id: number): FilamentMatchInput => ({ id, request: buildMatchRequest(id, { archiveId: 5 }, slots) });
    const { result, rerender } = renderHook(({ inputs }) => useFilamentMatches(inputs), {
      wrapper: makeWrapper(),
      initialProps: { inputs: [input(1), input(2)] },
    });
    await waitFor(() => expect(result.current.every((r) => r.eligibleBySlot.size === 1)).toBe(true));

    rerender({ inputs: [input(1)] });
    await waitFor(() => expect(result.current).toHaveLength(1));
    rerender({ inputs: [input(1), input(2)] });
    await waitFor(() => expect(printer2Calls).toBe(2));
    expect(result.current.find((r) => r.id === 2)?.eligibleBySlot.size).toBe(0);
    release();
    await waitFor(() => expect(result.current.find((r) => r.id === 2)?.eligibleBySlot.size).toBe(1));
  });

  it('returns one result per printer, looked up by id', async () => {
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        const body = (await req.json()) as { printer_id: number };
        return HttpResponse.json(previewWith(body.printer_id * 10));
      }),
    );
    const inputs: FilamentMatchInput[] = [1, 2].map((id) => ({
      id,
      request: buildMatchRequest(id, { archiveId: 5 }, [{ slot_id: 1 }]),
    }));
    const { result } = renderHook(() => useFilamentMatches(inputs), { wrapper: makeWrapper() });

    await waitFor(() => {
      expect(trayOf(result.current.find((r) => r.id === 1)!)).toBe(10);
      expect(trayOf(result.current.find((r) => r.id === 2)!)).toBe(20);
    });
  });

  it('does not show one printer\'s answer under another when the printer list changes', async () => {
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        const body = (await req.json()) as { printer_id: number };
        if (body.printer_id !== 1) await new Promise((resolve) => setTimeout(resolve, 400));
        return HttpResponse.json(previewWith(body.printer_id * 10));
      }),
    );
    const inputFor = (id: number): FilamentMatchInput => ({
      id,
      request: buildMatchRequest(id, { archiveId: 5 }, [{ slot_id: 1 }]),
    });
    const { result, rerender } = renderHook(({ ids }) => useFilamentMatches(ids.map(inputFor)), {
      wrapper: makeWrapper(),
      initialProps: { ids: [1, 2] as number[] },
    });
    await waitFor(() => expect(trayOf(result.current.find((r) => r.id === 1)!)).toBe(10));

    // Printer 1 is replaced by printer 3 (printer 2 was dropped too): printer 3
    // takes the first place in the list and must not inherit printer 1's answer.
    rerender({ ids: [3] });
    await waitFor(() => expect(result.current.map((r) => r.id)).toEqual([3]));
    expect(trayOf(result.current[0])).toBeUndefined();
    await waitFor(() => expect(trayOf(result.current[0])).toBe(30));
  });

  it('drops the answer to an older request when a newer one has been asked', async () => {
    server.use(
      http.post('/api/v1/queue/filament-match', async ({ request: req }) => {
        const body = (await req.json()) as { slots: Array<{ force_series_match: boolean }> };
        const series = body.slots[0].force_series_match;
        // The first (series on) answer arrives after the second one.
        if (series) await new Promise((resolve) => setTimeout(resolve, 600));
        return HttpResponse.json(previewWith(series ? 1 : 2));
      }),
    );
    const withSeries = (series: boolean): FilamentMatchInput => ({
      id: 1,
      request: buildMatchRequest(1, { archiveId: 5 }, [
        { slot_id: 1, force_color_match: true, force_series_match: series },
      ]),
    });
    const { result, rerender } = renderHook(({ input }) => useFilamentMatch(input), {
      wrapper: makeWrapper(),
      initialProps: { input: withSeries(true) },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    rerender({ input: withSeries(false) });
    await waitFor(() => expect(trayOf(result.current)).toBe(2));

    await new Promise((resolve) => setTimeout(resolve, 800));
    expect(trayOf(result.current)).toBe(2);
  });
});
