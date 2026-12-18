// Run with Node 20+. Read the locally rendered playground HTML on stdin.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const script = readFileSync(0, 'utf8').match(/<script type="module"[^>]*>([\s\S]*?)<\/script>/)[1];
const elements = {};
const pick = key => elements[key] ??= {selectedIndex: 0, add() {}, replaceChildren() {}, requestSubmit() {}};
const keys = [];
let text = 'First', lost = false;
Object.assign(globalThis, {
  document: {querySelector: pick}, Option: class {},
  FormData: class { constructor() { return [['student_id', 'ST001'], ['text', text]]; } },
  fetch: async (path, options) => {
    if (path === '/tools') return {json: async () => [{name: 'list_students', description: 'Find. Ask which student.', parameters: {properties: {}}}]};
    keys.push(options.headers['Idempotency-Key']);
    if (lost) throw new Error('Lost response');
    return {ok: true, json: async () => ({ok: true, data: {}})};
  }
});
await import('data:text/javascript;base64,' + Buffer.from(script).toString('base64'));
assert.equal(pick('#description').textContent, 'Find. Ask which student.');
pick('#sample').onclick();
assert.ok(pick('#caller').value && pick('#role').value);
assert.equal(JSON.parse(pick('#preview').textContent).caller_id, pick('#caller').value);
assert.equal(keys.length, 0);
pick('#caller').value = 'ST001';
pick('#role').value = 'teen';
async function submit(tool, loseResponse = false) {
  pick('#tool').value = tool;
  lost = loseResponse;
  await pick('form').onsubmit({preventDefault() {}});
  return keys.at(-1);
}
for (const tool of ['log_feedback', 'escalate_to_coach', 'reschedule_session']) {
  const key = await submit(tool, true);
  assert.ok(key);
  assert.equal(await submit(tool), key);
  assert.notEqual(await submit(tool), key);
}
const original = await submit('log_feedback', true);
text = 'Changed';
pick('form').oninput();
assert.notEqual(await submit('log_feedback'), original);
assert.equal(await submit('list_students'), undefined);
