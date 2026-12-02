import assert from 'node:assert/strict';
import test from 'node:test';
import { evaluateAudit } from './audit-dependencies.mjs';

function report(vulnerabilities) {
  return { auditReportVersion: 2, vulnerabilities };
}

function vulnerability(name, severity) {
  return {
    name, severity, nodes: [`node_modules/${name}`],
    via: [{ name, severity, url: `https://example.com/${name}` }],
  };
}

test('passes a clean report', () => {
  assert.deepEqual(evaluateAudit(report({})), { blocking: [] });
});

test('keeps info, low and moderate findings below the high severity threshold', () => {
  const clean = evaluateAudit(report({
    a: vulnerability('a', 'info'),
    b: vulnerability('b', 'low'),
    c: vulnerability('c', 'moderate'),
  }));
  assert.deepEqual(clean, { blocking: [] });
});

test('blocks high and critical findings', () => {
  const result = evaluateAudit(report({
    a: vulnerability('a', 'high'),
    b: vulnerability('b', 'critical'),
    c: vulnerability('c', 'moderate'),
  }));
  assert.deepEqual(result, { blocking: ['a', 'b'] });
});

test('blocks a high finding on a package and on every parent npm reports as affected', () => {
  const result = evaluateAudit(report({
    leaf: vulnerability('leaf', 'high'),
    middle: { severity: 'high', via: ['leaf'], nodes: ['node_modules/middle'] },
    tool: { severity: 'high', via: ['middle'], nodes: ['node_modules/tool'] },
  }));
  assert.deepEqual(result, { blocking: ['leaf', 'middle', 'tool'] });
});

test('rejects registry errors and unsupported or malformed reports', () => {
  for (const invalid of [null, {}, { error: 'registry unavailable' },
    { auditReportVersion: 1, vulnerabilities: {} }, { auditReportVersion: 2, vulnerabilities: [] },
    { auditReportVersion: 2 }]) {
    assert.throws(() => evaluateAudit(invalid), /supported vulnerability report/);
  }
});

test('rejects a vulnerability with an unknown or missing severity', () => {
  for (const severity of ['urgent', undefined]) {
    assert.throws(
      () => evaluateAudit(report({ a: { ...vulnerability('a', 'high'), severity } })),
      /Invalid vulnerability severity for a/,
    );
  }
});
