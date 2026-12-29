import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { validatePins } from '../scripts/check-workflow-pins.mjs';

test('validate caller pins using the upstream default branch graph', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'workflow-pins-test-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const upstream = join(root, 'upstream');
  mkdirSync(upstream);
  const git = (...args) => execFileSync('git', args, {
    cwd: upstream,
    env: { ...process.env, GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: '/dev/null' },
    encoding: 'utf8',
  }).trim();
  const commit = (message) => {
    git('add', '.');
    git('commit', '--quiet', '--allow-empty', '-m', message);
    return git('rev-parse', 'HEAD');
  };

  git('init', '--quiet', '--initial-branch=trunk');
  git('config', 'user.email', 'fixture@example.com');
  git('config', 'user.name', 'Fixture');
  const withoutWorkflow = commit('Initial');
  mkdirSync(join(upstream, '.github/workflows'), { recursive: true });
  writeFileSync(join(upstream, '.github/workflows/reusable.yml'),
    'on: {workflow_call: {inputs: {release_infra_ref: {required: true, type: string}}}}\n');
  writeFileSync(join(upstream, '.github/workflows/ci.yml'), 'on: [push, pull_request]\n');
  writeFileSync(join(upstream, '.github/workflows/scalar.yml'), 'on: workflow_call\n');
  writeFileSync(join(upstream, '.github/workflows/list.yml'), 'on: [push, workflow_call]\n');
  const ancestor = commit('Add reusable workflow');
  git('switch', '--quiet', '-c', 'diverged');
  const divergent = commit('Off default branch');
  git('switch', '--quiet', 'trunk');
  const tip = commit('Default branch tip');
  git('switch', '--quiet', '-c', 'ahead');
  const ahead = commit('Ahead of default branch');
  git('switch', '--quiet', 'trunk');

  const file = join(root, 'caller.yaml');
  const caller = (pin, input = pin, workflow = 'reusable.yml') => {
    const reference = `curedbylethe/release-infra/.github/workflows/${workflow}`;
    const withInput = input === null ? '' : `, with: {release_infra_ref: "${input}"}`;
    // Exercise flow mappings and quoted keys in addition to the shipped block-style callers.
    writeFileSync(file, `jobs: {release: {"uses": "${reference}@${pin}"${withInput}}}\n`);
  };

  for (const pin of [tip, ancestor]) {
    caller(pin);
    assert.deepEqual(validatePins([file], upstream), { checked: 1, errors: [] });
  }
  for (const pin of [divergent, ahead, '1'.repeat(40)]) {
    caller(pin);
    const { errors } = validatePins([file], upstream);
    assert.equal(errors.length, 1);
    assert.match(errors[0], /not on the upstream default branch/);
    assert.ok(errors[0].includes(pin));
    assert.ok(errors[0].includes(file));
  }

  for (const workflow of ['scalar.yml', 'list.yml']) {
    caller(tip, null, workflow);
    assert.deepEqual(validatePins([file], upstream), { checked: 1, errors: [] });
  }
  caller(tip, null, 'ci.yml');
  assert.match(validatePins([file], upstream).errors[0], /does not declare workflow_call/);

  caller(withoutWorkflow);
  assert.match(validatePins([file], upstream).errors[0], /workflow file is missing/);
  caller(tip, ancestor);
  assert.match(validatePins([file], upstream).errors[0], /set release_infra_ref to the same SHA/);
  caller(tip, null);
  assert.match(validatePins([file], upstream).errors[0], /add the required release_infra_ref/);
  caller('trunk');
  assert.match(validatePins([file], upstream).errors[0], /full 40-hex SHA/);

  caller(tip);
  const shallow = join(root, 'shallow');
  git('clone', '--quiet', '--depth=1', pathToFileURL(upstream).href, shallow);
  for (const remote of [shallow, join(root, 'missing-repository')]) {
    const { checked, errors } = validatePins([file], remote);
    assert.equal(checked, 0);
    assert.equal(errors.length, 1);
    assert.match(errors[0], /unable to verify upstream default-branch history/);
    assert.ok(errors[0].includes(tip));
  }

  writeFileSync(file, 'jobs: {other: {uses: other/repo/.github/workflows/reusable.yml@main}}\n');
  assert.deepEqual(validatePins([file], 'unneeded'), { checked: 0, errors: [] });
  writeFileSync(file, 'jobs: {broken\n');
  assert.match(validatePins([file], upstream).errors[0], /cannot read or parse workflow YAML/);
});
