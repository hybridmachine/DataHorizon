// SPDX-License-Identifier: GPL-3.0-only
// Optional end-to-end check. Run with Node 20+, Playwright and an isolated Chromium.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {createHash} = require('node:crypto');
const {once} = require('node:events');
const {mkdtemp, readFile, rm} = require('node:fs/promises');
const {tmpdir} = require('node:os');
const {join} = require('node:path');
const {createInterface} = require('node:readline');
const {setTimeout: delay} = require('node:timers/promises');
const {chromium} = require('playwright');

const sha = data => createHash('sha256').update(data).digest('hex');

async function verify(page, {url, token}, temp) {
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.setDefaultTimeout(10000);
    await page.goto(url + '/docs');
    const routes = page.locator('#endpoint');
    const upload = page.locator('#upload');
    const link = page.locator('#download');
    await page.locator('#endpoint option').first().waitFor({state:'attached'});
    const options = await page.locator('#endpoint option').allTextContents();
    async function select(resource) {
        const index = options.findIndex(label => label.startsWith(resource + ' — '));
        assert(index >= 0, resource);
        await routes.selectOption(String(index));
    }
    async function send() {
        await page.locator('#run').click();
        await page.locator('#run:enabled').waitFor();
        return page.locator('#result').innerText();
    }
    async function request(path, body) {
        const reply = await fetch(url + path, {
            method: body ? 'POST' : 'GET', headers: {Authorization:'Bearer ' + token, 'Content-Type':'application/json'},
            body: JSON.stringify(body), redirect:'error'
        });
        const data = await reply.json();
        assert.equal(reply.status, 200, JSON.stringify(data));
        return data;
    }
    async function finish(job) {
        for (let i = 0; i < 200 && job.status === 'running'; ++i) {
            await delay(25);
            job = await request('/v1/jobs/' + job.job_id);
        }
        assert.equal(job.status, 'completed', JSON.stringify(job.error));
        return job.result;
    }
    assert.equal(await page.locator('#path').inputValue(), '/v1/capabilities');
    for (const index of options.keys()) await routes.selectOption(String(index));
    assert.deepEqual(errors, []);
    await page.locator('#token').fill(token);
    await select('PUT /v1/uploads/{upload}');
    await page.setViewportSize({width:390, height:844});
    assert(await page.locator('body').evaluate(body => body.scrollWidth <= document.documentElement.clientWidth));
    assert.match(await send(), /Use \/v1\/uploads\//);
    await page.locator('#path').fill('/v1/uploads/text');
    const example = await page.locator('#body').inputValue();
    assert.equal(JSON.parse((await send()).slice(4)).sha256, sha(example));
    await request('/v1/uploads/text/release', {});
    for (const format of ['xlsx', 'ods']) {
        const path = join(__dirname, 'fixtures', 'fidelity.' + format);
        const bytes = await readFile(path);
        await select('PUT /v1/uploads/{upload}');
        await upload.setInputFiles(path);
        assert(await page.locator('#body').isHidden());
        await page.locator('#clear').click();
        assert(await page.locator('#body').isVisible());
        await upload.setInputFiles(path);
        await page.locator('#path').fill('/v1/uploads/' + format);
        const receipt = JSON.parse((await send()).slice(4));
        assert.deepEqual(receipt, {bytes:bytes.length, sha256:sha(bytes), upload_id:format});
        await select('POST /v1/import/' + format + '/jobs');
        assert(await upload.isHidden());
        assert.equal(await upload.inputValue(), '');
        await page.locator('#body').fill(JSON.stringify({
            job_id:'read-' + format, upload_id:format, upload_sha256:receipt.sha256, scope:'workbook'
        }));
        const review = await finish(JSON.parse((await send()).slice(4)));
        assert(review.stored_cells > 0);
        const book = await request('/v1/open', {path:join(temp, format + '.dhwb'), create:true});
        const base = '/v1/workbooks/' + book.id;
        const imported = await request(base + '/operations', {
            action:'workbook_import', operation_id:'apply-' + format, expected_state:book.state,
            stage_id:review.stage_id, stage_digest:review.stage_digest, target:'replace_empty'
        });
        assert.equal(imported.imported.cells, review.stored_cells);
        await request('/v1/uploads/' + format + '/release', {upload_sha256:receipt.sha256});
        const exported = await finish(await request(base + '/export/' + format + '/jobs', {
            job_id:'write-' + format, mode:'formulas'
        }));
        await select('GET /v1/exports/{export}');
        await page.locator('#path').fill('/v1/exports/' + exported.export_id);
        assert((await send()).includes(exported.sha256));
        const [file] = await Promise.all([page.waitForEvent('download'), link.click()]);
        assert.equal(file.suggestedFilename(), 'export.' + format);
        const saved = await readFile(await file.path());
        assert.equal(saved.length, exported.bytes);
        assert.equal(sha(saved), exported.sha256);
        await request('/v1/exports/' + exported.export_id + '/release', {});
        assert.match(await send(), /^404/);
        assert(await link.isHidden());
        await request(base + '/close', {});
        console.log(format, bytes.length, 'uploaded bytes,', review.stored_cells, 'cells reviewed,', saved.length, 'downloaded bytes');
    }
    assert.deepEqual(errors, []);
    console.log(options.length, 'resources selected, no script errors');
}

async function main() {
    const temp = await mkdtemp(join(tmpdir(), 'dh-explorer-'));
    const service = spawn(process.env.PYTHON || 'python3', [
        '-I', '-B', join(__dirname, '..', 'service', 'datahorizon', 'launch.py')
    ], {stdio:['ignore','pipe','inherit']});
    const stopped = once(service, 'close');
    let browser;
    try {
        const reader = createInterface({input:service.stdout});
        const first = await Promise.race([once(reader, 'line'), stopped]);
        reader.close();
        if (typeof first[0] !== 'string') throw Error('The temporary service exited before startup');
        const config = JSON.parse(first[0]);
        browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
        console.log('Chromium', browser.version());
        await verify(await browser.newPage(), config, temp);
    } finally {
        service.kill();
        try {
            if (browser) await browser.close();
            await stopped;
        } finally {
            await rm(temp, {recursive:true, force:true});
        }
    }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
