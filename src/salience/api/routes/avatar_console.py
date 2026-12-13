"""Same-origin avatar management shell served without data or credentials."""

from secrets import token_urlsafe

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

CONSOLE_PATH = "/creative/avatars"
router = APIRouter(include_in_schema=False)


@router.get(CONSOLE_PATH)
def avatar_console():
    nonce = token_urlsafe(24)
    return HTMLResponse(
        _PAGE.replace("PAGE_NONCE", nonce),
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": (
                "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
                f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                "connect-src 'self'; img-src blob:; media-src blob:"
            ),
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Avatar inventory · Salience</title>
<style nonce="PAGE_NONCE">
  :root { color-scheme: light dark; font-family: system-ui, sans-serif; }
  body { max-width: 56rem; margin: 3rem auto; padding: 0 1.25rem; }
  form, fieldset { display: grid; gap: .75rem; padding: 1rem; margin: 0 0 1rem; }
  form { padding: 0; }
  fieldset { border: 1px solid GrayText; border-radius: .5rem; }
  label { display: grid; gap: .25rem; }
  input, select, button { font: inherit; padding: .45rem; }
  button, input[type=checkbox] { cursor: pointer; }
  .inline { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }
  .fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr)); gap: .75rem; }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; }
  img, video { max-width: 100%; max-height: 32rem; }
</style>
</head>
<body>
<main>
<h1>Avatar inventory</h1>
<form id="inventory" autocomplete="off">
  <fieldset>
    <legend>Session</legend>
    <label>Access token <input type="password" id="token" autocomplete="off" spellcheck="false"></label>
    <label>Program ID <input name="program" required spellcheck="false"></label>
    <div class="inline"><button type="button" id="lock">Clear session</button></div>
  </fieldset>
  <fieldset>
    <legend>Avatar revision</legend>
    <div class="fields">
      <label>Avatar ID <input name="artifact" spellcheck="false"></label>
      <label>Revision <input name="revision" type="number" min="1" max="2147483647"></label>
      <label>Label <input name="label" maxlength="120"></label>
    </div>
    <div class="fields">
      <label>Likeness asset ID <input name="likeness_asset" spellcheck="false"></label>
      <label>Likeness identity ID <input name="likeness_identity" spellcheck="false"></label>
      <label>Voice asset ID <input name="voice_asset" spellcheck="false"></label>
      <label>Voice identity ID <input name="voice_identity" spellcheck="false"></label>
    </div>
    <div class="inline">
      <button name="action" value="list">List</button>
      <button name="action" value="inspect">Inspect</button>
      <button name="action" value="create">Create</button>
      <button name="action" value="revise">Revise</button>
    </div>
  </fieldset>
  <fieldset>
    <legend>Role access</legend>
    <div class="fields">
      <label>Role <select name="role"><option>likeness</option><option>voice</option></select></label>
      <label>Channel <input name="channel" maxlength="128"></label>
      <label>Territory <input name="territory" maxlength="64"></label>
    </div>
    <label class="inline"><input type="checkbox" name="commercial_use">Commercial use</label>
    <div class="inline">
      <button name="action" value="media">Preview protected media</button>
      <button name="action" value="revoke">Revoke role</button>
    </div>
  </fieldset>
</form>
<p id="status" role="status"></p>
<div id="media"></div>
<pre id="result"></pre>
</main>
<script nonce="PAGE_NONCE">
"use strict";
const form = document.querySelector("#inventory");
const tokenInput = document.querySelector("#token");
const status = document.querySelector("#status");
const result = document.querySelector("#result");
const media = document.querySelector("#media");
let requestController;
let previewUrl;

function resetResult() {
  requestController?.abort();
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = undefined;
  media.replaceChildren();
  result.textContent = "";
  status.textContent = "";
}

function clearSession() {
  resetResult();
  form.reset();
  tokenInput.value = "";
}

document.querySelector("#lock").addEventListener("click", clearSession);
window.addEventListener("pagehide", clearSession);

function fieldsFor(action, value, present) {
  const need = (name, label) => {
    const entry = value(name);
    if (!entry) throw new Error("Enter " + label + ".");
    return entry;
  };
  const path = "/v1/programs/" + encodeURIComponent(need("program", "a program ID")) + "/avatars";
  if (action === "list") return {path};
  const entry = action === "create" ? path : path + "/" + encodeURIComponent(need("artifact", "an avatar ID"));
  const revision = value("revision");
  if (action === "inspect") return {path: entry + (revision ? "?revision=" + encodeURIComponent(revision) : "")};
  if (action === "media" || action === "revoke" || action === "revise") need("revision", "a revision number");
  const role = value("role");
  if (action === "media") {
    const query = new URLSearchParams({
      purpose: "retrieve",
      channel: need("channel", "a channel"),
      territory: need("territory", "a territory"),
      commercial_use: present("commercial_use")
    });
    return {path: entry + "/revisions/" + encodeURIComponent(revision) + "/" + role + "/media?" + query};
  }
  if (action === "revoke") return {path: entry + "/revoke", body: {role, revision: Number(revision)}};
  const body = {label: need("label", "a label")};
  for (const kind of ["likeness", "voice"]) {
    const asset = value(kind + "_asset");
    const identity = value(kind + "_identity");
    if (asset || identity) {
      body[kind] = {
        asset_id: need(kind + "_asset", "a " + kind + " asset ID"),
        identity_id: need(kind + "_identity", "a " + kind + " identity ID")
      };
    }
  }
  if (action === "create") return {path, body};
  body.expected_revision = Number(revision);
  return {path: entry + "/revisions", body};
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  resetResult();
  const action = event.submitter?.value || "list";
  const controller = new AbortController();
  requestController = controller;
  try {
    const token = tokenInput.value.trim();
    if (!token) throw new Error("Enter an access token.");
    const formData = new FormData(form);
    const {path, body} = fieldsFor(action, (name) => String(formData.get(name) || "").trim(), (name) => formData.has(name));
    if (action === "revoke" && !window.confirm("Revoke this avatar role?")) return;
    const headers = {"Authorization": "Bearer " + token};
    if (body) headers["Content-Type"] = "application/json";
    const response = await fetch(path, {
      method: body ? "POST" : "GET", headers, body: body && JSON.stringify(body),
      credentials: "omit", cache: "no-store", redirect: "error", signal: controller.signal
    });
    if (!response.ok) throw new Error("Request failed (" + response.status + ").");
    if (action !== "media") {
      const data = await response.json();
      if (!controller.signal.aborted) result.textContent = JSON.stringify(data, null, 2);
      return;
    }
    const blob = await response.blob();
    if (controller.signal.aborted) return;
    const match = /^(image|audio|video)\//.exec(blob.type);
    if (!match) throw new Error("This media type cannot be previewed.");
    previewUrl = URL.createObjectURL(blob);
    const element = document.createElement(match[1] === "image" ? "img" : match[1]);
    if (element.tagName === "IMG") element.alt = "Avatar likeness";
    else element.controls = true;
    element.src = previewUrl;
    media.replaceChildren(element);
  } catch (error) {
    if (!controller.signal.aborted) status.textContent = error.message;
  }
});
</script>
</body>
</html>
"""
