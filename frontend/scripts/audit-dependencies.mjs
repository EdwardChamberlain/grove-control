import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const severities = ['info', 'low', 'moderate', 'high', 'critical'];

/**
 * Decide whether an `npm audit --json` report passes. Any high or critical
 * vulnerability, in production or development dependencies, is blocking.
 * A report that cannot be trusted (a registry error, an unsupported format or an
 * unknown severity) throws, so the job fails instead of passing silently.
 */
export function evaluateAudit(report) {
  if (report?.error || report?.auditReportVersion !== 2 ||
      !report.vulnerabilities || typeof report.vulnerabilities !== 'object' ||
      Array.isArray(report.vulnerabilities)) {
    throw new Error('npm audit did not return a supported vulnerability report');
  }

  const blocking = [];
  for (const [name, vulnerability] of Object.entries(report.vulnerabilities)) {
    if (!severities.includes(vulnerability?.severity)) {
      throw new Error(`Invalid vulnerability severity for ${name}`);
    }
    if (['high', 'critical'].includes(vulnerability.severity)) blocking.push(name);
  }
  return { blocking };
}

function main() {
  const frontendDir = fileURLToPath(new URL('..', import.meta.url));
  const audit = spawnSync('npm', ['audit', '--json', '--audit-level=high'], {
    cwd: frontendDir,
    encoding: 'utf8',
  });
  if (audit.error || audit.signal || ![0, 1].includes(audit.status)) {
    throw new Error('Could not run npm audit', { cause: audit.error ?? audit.stderr });
  }
  const { blocking } = evaluateAudit(JSON.parse(audit.stdout));

  if (blocking.length > 0) {
    console.error(`Blocking high or critical vulnerabilities: ${blocking.join(', ')}`);
    console.error(audit.stdout);
    process.exitCode = 1;
  } else {
    console.log('Frontend audit passed: no high or critical vulnerabilities.');
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main();
  } catch (error) {
    console.error(error);
    process.exitCode = 1;
  }
}
