import assert from 'node:assert/strict';
import test from 'node:test';
import { stateDatabase } from '../../app/src/main/python/web/static/js/pages/settings/state-database.js';

test('classic settings shows a failed export without navigating away', () => {
  const messages = [];
  const settings = {
    ...stateDatabase(),
    showToast: (...message) => messages.push(message),
  };
  const frameLoad = (textContent) => ({
    target: { contentDocument: { body: { textContent } } },
  });

  settings.showDatabaseExportError(frameLoad(''));
  assert.deepEqual(messages, []);
  settings.showDatabaseExportError(frameLoad(JSON.stringify({ detail: 'The backup ZIP exceeds 256 MiB' })));
  assert.deepEqual(messages, [['The backup ZIP exceeds 256 MiB', 'error']]);
});
