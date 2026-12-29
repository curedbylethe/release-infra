import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { FAILSAFE_SCHEMA, load } from 'js-yaml';

const upstreamUrl = 'https://github.com/curedbylethe/release-infra.git';
const workflowPrefix = 'curedbylethe/release-infra/.github/workflows/';
const pinFormat = /^([a-z0-9_.-]+\.ya?ml)@([a-f0-9]{40})$/i;

function parseWorkflow(yaml) {
  return load(yaml, { schema: FAILSAFE_SCHEMA }) ?? {};
}

function git(cwd, ...args) {
  return execFileSync('git', args, {
    cwd,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, GIT_TERMINAL_PROMPT: '0' },
    maxBuffer: 16 * 1024 * 1024,
    timeout: 120_000,
  });
}

export function validatePins(files, upstream = upstreamUrl) {
  const errors = [];
  const pins = [];
  for (const file of files) {
    let workflow;
    try {
      workflow = parseWorkflow(readFileSync(file, 'utf8'));
    } catch (error) {
      const line = error.mark ? ` at line ${error.mark.line + 1}` : '';
      errors.push(`${JSON.stringify(file)}: cannot read or parse workflow YAML${line}. Fix the caller and rerun.`);
      continue;
    }

    for (const [name, job] of Object.entries(workflow.jobs ?? {})) {
      const uses = job?.uses;
      if (typeof uses !== 'string' || !uses.toLowerCase().startsWith(workflowPrefix)) continue;
      const location = `${JSON.stringify(file)} job ${JSON.stringify(name)} (${JSON.stringify(uses)})`;
      const match = pinFormat.exec(uses.slice(workflowPrefix.length));
      if (!match) {
        errors.push(`${location}: use a reusable workflow path pinned to a full 40-hex SHA from the upstream default branch.`);
        continue;
      }
      const [, workflowFile, sha] = match;
      const input = job.with?.release_infra_ref;
      if (Object.hasOwn(job.with ?? {}, 'release_infra_ref') &&
          (typeof input !== 'string' || input.toLowerCase() !== sha.toLowerCase())) {
        errors.push(`${location}: set release_infra_ref to the same SHA as uses (found ${JSON.stringify(input)}).`);
      }
      pins.push({ location, workflowFile, sha: sha.toLowerCase(), input });
    }
  }
  if (pins.length === 0) return { checked: 0, errors };

  const scratch = mkdtempSync(join(tmpdir(), 'release-infra-history-'));
  try {
    const repo = join(scratch, 'upstream.git');
    let history;
    try {
      // Clone the remote's HEAD with complete ancestry, independently of any caller refs.
      git(scratch, 'clone', '--quiet', '--bare', '--single-branch', '--no-tags', '--no-local', '--', upstream, repo);
      if (git(repo, 'rev-parse', '--is-shallow-repository').trim() !== 'false') {
        throw new Error('upstream history is shallow');
      }
      history = new Set(git(repo, 'rev-list', 'HEAD').trim().split('\n'));
    } catch {
      for (const { location } of pins) {
        errors.push(`${location}: unable to verify upstream default-branch history. Check Git access and availability of complete upstream history, then rerun.`);
      }
      return { checked: 0, errors };
    }

    for (const { location, workflowFile, sha, input } of pins) {
      if (!history.has(sha)) {
        errors.push(`${location}: pin is not on the upstream default branch. Choose a merged SHA containing this workflow and update release_infra_ref where used.`);
        continue;
      }

      const path = `.github/workflows/${workflowFile}`;
      try {
        const entry = git(repo, 'ls-tree', '--format=%(objecttype)', sha, '--', path).trim();
        if (entry !== 'blob') {
          errors.push(`${location}: workflow file is missing at this pin. Choose a merged SHA containing ${path}.`);
          continue;
        }

        const called = parseWorkflow(git(repo, 'show', `${sha}:${path}`));
        const events = called.on;
        const reusable = events === 'workflow_call' ||
          (Array.isArray(events) && events.includes('workflow_call')) ||
          Object.hasOwn(events ?? {}, 'workflow_call');
        if (!reusable) {
          errors.push(`${location}: pinned workflow does not declare workflow_call. Choose a reusable workflow at a merged SHA.`);
          continue;
        }

        const settings = events?.workflow_call?.inputs?.release_infra_ref;
        if (settings?.required === 'true' && input === undefined) {
          errors.push(`${location}: add the required release_infra_ref input with the same SHA as uses.`);
        }
      } catch {
        errors.push(`${location}: unable to verify the workflow at this pin. Check that the upstream Git tree and workflow YAML are readable, then rerun.`);
      }
    }
    return { checked: pins.length, errors };
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const files = process.argv.slice(2);
  if (files.length === 0) {
    console.error('Usage: node scripts/check-workflow-pins.mjs <workflow.yml> [workflow.yaml ...]');
    process.exitCode = 2;
  } else {
    const { checked, errors } = validatePins(files);
    if (errors.length > 0) {
      for (const error of errors) console.error(error);
      process.exitCode = 1;
    } else {
      console.log(`Validated ${checked} release-infra workflow pin(s) in ${files.length} file(s).`);
    }
  }
}
