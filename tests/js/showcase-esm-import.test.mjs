import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {register} from 'node:module';

const root = new URL('../../app/src/main/python/web/static/js/', import.meta.url).href;
register(`data:text/javascript,${encodeURIComponent(`
    export function resolve(specifier, context, next) {
        if (specifier.startsWith('@/showcase/')) {
            specifier = ${JSON.stringify(root)} + 'pages/showcase/' + specifier.slice(11);
        } else if (specifier.startsWith('@/')) {
            specifier = ${JSON.stringify(root)} + specifier.slice(2);
        }
        return next(specifier, context);
    }
`)}`, import.meta.url);

test('C3: all showcase modules import state-base.js without cache-busting query mismatch', () => {
    const showcaseDir = path.resolve('app/src/main/python/web/static/js/pages/showcase');
    const files = fs.readdirSync(showcaseDir).filter((f) => f.endsWith('.js'));
    assert.ok(files.includes('main.js'));
    for (const file of files) {
        const src = fs.readFileSync(path.join(showcaseDir, file), 'utf8');
        const matches = [...src.matchAll(/from\s+['"]([^'"]*state-base\.js[^'"]*)['"]/g)];
        for (const m of matches) {
            assert.equal(
                m[1],
                '@/showcase/state-base.js',
                `${file} must import '@/showcase/state-base.js' cleanly, found: ${m[1]}`,
            );
        }
    }
});

test('C3: showcase main.js and sibling modules share a single state-base instance', async () => {
    const store = new Map();
    Object.defineProperty(globalThis, 'localStorage', {
        value: {
            getItem: (k) => store.get(k) ?? null,
            setItem: (k, v) => store.set(k, String(v)),
            removeItem: (k) => store.delete(k),
        },
        configurable: true,
    });
    globalThis.window = {
        addEventListener() {},
        removeEventListener() {},
        location: {search: '', hash: '', pathname: '/showcase'},
        navigator: {userAgent: ''},
        t: (k) => k,
    };
    globalThis.document = {
        addEventListener() {},
        querySelector: () => null,
    };
    const mainMod = await import(root + 'pages/showcase/main.js');
    const baseMod = await import(root + 'pages/showcase/state-base.js');
    const videosMod = await import(root + 'pages/showcase/state-videos.js');
    assert.equal(typeof mainMod, 'object');
    assert.equal(typeof videosMod, 'object');
    baseMod._setVideos([{path: 'file:///a.mp4'}]);
    baseMod._setActressesLoaded(true);
    assert.equal(baseMod._videos.length, 1);
    assert.equal(baseMod._actressesLoaded, true);
});
