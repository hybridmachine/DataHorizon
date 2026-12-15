# SPDX-License-Identifier: GPL-3.0-only
"""Self-contained OpenAPI explorer served by the local development service."""

EXPLORER = r"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DataHorizon API explorer</title>
<style>
body{font:16px/1.45 system-ui;max-width:900px;margin:32px auto;padding:0 20px;color:#202932}
input,select,textarea,button{font:inherit;margin:5px 0 12px;padding:8px;box-sizing:border-box;max-width:100%}
textarea,input,#endpoint,#example{width:100%}
label{display:block}
textarea,pre,#path{font:14px/1.5 ui-monospace,monospace}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f0f3f6;padding:16px}
a{color:#175c9a}
[hidden]{display:none}
</style>
<h1>DataHorizon API explorer</h1>
<p>Loopback development service. <a href="/openapi.json">OpenAPI schema</a></p>
<label>Resource<select id="endpoint"></select></label>
<label hidden>Operation<select id="example"></select></label>
<label>Local bearer token<input id="token" type="password" autocomplete="off"></label>
<label>Method<select id="method"><option>GET</option><option>POST</option><option>PUT</option></select></label>
<label>Path<input id="path" value="/v1/capabilities" spellcheck="false"></label>
<div id="package" hidden>
  <label>Spreadsheet file<input type="file" id="upload"></label>
  <button id="clear" hidden>Use text instead</button>
  <p>Replace {upload} in the path with a unique ID. Choose a file to send its exact bytes.
  The text example tests the transfer only.</p>
</div>
<label id="editor" hidden><span id="bodyLabel">JSON body</span>
<textarea id="body" rows="8" spellcheck="false">{}</textarea></label>
<button id="run">Send request</button>
<pre id="result" aria-live="polite">Ready</pre>
<a id="download" hidden>Save export</a>
<script>
const byId = id => document.getElementById(id);
const endpoint = byId('endpoint'), example = byId('example'), method = byId('method');
const upload = byId('upload'), body = byId('body'), out = byId('result');
const run = byId('run'), download = byId('download');
function showBody() {
    const binary = method.value === 'PUT';
    byId('package').hidden = !binary;
    byId('clear').hidden = !upload.files.length;
    byId('editor').hidden = method.value === 'GET' || (binary && upload.files.length > 0);
    byId('bodyLabel').textContent = binary ? 'Text body (UTF-8)' : 'JSON body';
}
function resetFile() {
    upload.value = '';
    showBody();
}
method.onchange = resetFile;
upload.onchange = showBody;
byId('clear').onclick = resetFile;
async function loadExamples() {
    const api = await (await fetch('/openapi.json')).json();
    const resolve = schema => schema?.$ref ? api.components.schemas[schema.$ref.split('/').pop()] : schema;
    const routes = [];
    for (const [path, methods] of Object.entries(api.paths)) {
        for (const [verb, op] of Object.entries(methods)) {
            const name = verb.toUpperCase();
            endpoint.add(new Option(name + ' ' + path + ' — ' + op.summary, routes.length));
            routes.push({path, name, content: op.requestBody?.content});
        }
    }
    endpoint.onchange = () => {
        const {path, name, content} = routes[endpoint.value];
        byId('path').value = path;
        method.value = name;
        resetFile();
        const schema = resolve(content?.['application/json']?.schema) || {};
        const variants = schema.oneOf?.map(resolve) || [schema];
        example.replaceChildren();
        for (const variant of variants) {
            const label = variant.title || variant.example?.action || 'Request';
            example.add(new Option(label, JSON.stringify(variant.example || {}, null, 2)));
        }
        example.parentElement.hidden = variants.length < 2;
        example.onchange = () => { body.value = example.value; };
        body.value = content?.['application/octet-stream']?.example ?? example.value;
    };
    endpoint.selectedIndex = Math.max(0, routes.findIndex(route => route.path === '/v1/capabilities'));
    endpoint.onchange();
}
loadExamples().catch(error => { out.textContent = String(error); });

const formats = new Map([
    ['application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'xlsx'],
    ['application/vnd.oasis.opendocument.spreadsheet', 'ods']
]);
async function present(response) {
    const type = (response.headers.get('Content-Type') || '').split(';')[0];
    if (type === 'application/json') {
        out.textContent = response.status + '\n' + JSON.stringify(await response.json(), null, 2);
        return;
    }
    const format = formats.get(type);
    if (!response.ok || !format) throw Error('Unexpected response ' + response.status + ' ' + type);
    const file = await response.blob();
    if (!file.size || file.size !== Number(response.headers.get('Content-Length')))
        throw Error('Incomplete download. Check the export job before retrying.');
    const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
    const hex = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
    out.textContent = response.status + '\n' + file.size + ' bytes\nSHA-256 ' + hex +
        '\nCompare both values with the export job before saving.';
    download.download = 'export.' + format;
    download.textContent = 'Save ' + download.download;
    download.href = URL.createObjectURL(file);
    download.hidden = false;
}
run.onclick = async () => {
    run.disabled = true;
    out.textContent = 'Sending…';
    if (!download.hidden) {
        URL.revokeObjectURL(download.href);
        download.removeAttribute('href');
        download.hidden = true;
    }
    try {
        const verb = method.value, path = byId('path').value;
        if (!path.startsWith('/v1/')) throw Error('Use a /v1/ path');
        const headers = {'Authorization': 'Bearer ' + byId('token').value};
        let payload;
        if (verb === 'PUT') {
            if (!/^\/v1\/uploads\/[A-Za-z0-9_-]{1,64}$/.test(path))
                throw Error('Use /v1/uploads/ followed by 1–64 letters, digits, underscores or hyphens.');
            headers['Content-Type'] = 'application/octet-stream';
            payload = upload.files[0] ?? body.value;
        } else if (verb === 'POST') {
            headers['Content-Type'] = 'application/json';
            payload = body.value;
        }
        await present(await fetch(path, {method:verb, headers, body:payload, redirect:'error'}));
    } catch (error) {
        out.textContent = String(error);
    } finally {
        run.disabled = false;
    }
};
</script>
</html>"""
