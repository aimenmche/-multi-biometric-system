"""
Frontend JavaScript regression tests (executed in Node's ``vm`` module) and static checks.

Runs the real ``frontend/js/*.js`` files against a mocked DOM, localStorage and fetch
to verify API/UI wiring, XSS escaping, settings persistence and admin dashboard logic.
Skipped automatically when Node.js is not installed (static checks always run).
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent

NODE_AVAILABLE = shutil.which("node") is not None
needs_node = pytest.mark.skipif(NODE_AVAILABLE is False, reason="Node.js not installed")

HARNESS_TEMPLATE = r"""
const fs = require('fs');
const vm = require('vm');
const { TextEncoder, TextDecoder } = require('util');

const rawSetTimeout = setTimeout;
const rawClearTimeout = clearTimeout;
const SCRIPT_PATHS = __SCRIPTS_JSON__;
const SCENARIO = __SCENARIO_JSON__;

const fetchCalls = [];
let fetchHandler = null;
const timers = new Map();
let nextTimerId = 1;
const domListeners = [];
const elements = {};

function makeClassList() {
    const set = new Set();
    return {
        add(...cls) { cls.forEach(c => { if (c) set.add(c); }); },
        remove(...cls) { cls.forEach(c => set.delete(c)); },
        contains(c) { return set.has(c); },
        toggle(c) { if (set.has(c)) { set.delete(c); return false; } set.add(c); return true; },
        toString() { return Array.from(set).join(' '); },
    };
}

function makeElement(id) {
    return {
        id,
        innerHTML: '',
        textContent: '',
        value: '',
        disabled: false,
        checked: false,
        style: {},
        classList: makeClassList(),
        _listeners: {},
        addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); },
        removeEventListener() {},
        appendChild(child) { return child; },
        remove() {},
        click() {},
        focus() {},
        closest() { return this; },
        querySelectorAll() { return []; },
        getContext() { return { drawImage() {}, clearRect() {} }; },
        toDataURL() { return 'data:image/jpeg;base64,Zm9v'; },
        play() { return Promise.resolve(); },
        pause() {},
    };
}

function getElementById(id) {
    if (!elements[id]) elements[id] = makeElement(id);
    return elements[id];
}

function makeStorage() {
    const map = new Map();
    return {
        getItem(k) { k = String(k); return map.has(k) ? map.get(k) : null; },
        setItem(k, v) { map.set(String(k), String(v)); },
        removeItem(k) { map.delete(String(k)); },
        clear() { map.clear(); },
    };
}

const locationObj = {
    origin: 'http://127.0.0.1:8000',
    protocol: 'http:',
    hostname: '127.0.0.1',
    host: '127.0.0.1:8000',
    port: '8000',
    pathname: '/static/index.html',
    href: 'http://127.0.0.1:8000/static/index.html',
};

const sandbox = {
    console: { log() {}, warn() {}, error() {}, info() {} },
    location: locationObj,
    navigator: { mediaDevices: { getUserMedia: async () => { throw new Error('camera disabled in tests'); } } },
    localStorage: makeStorage(),
    sessionStorage: makeStorage(),
    TextEncoder,
    TextDecoder,
    setTimeout(fn) { const id = nextTimerId++; timers.set(id, fn); return id; },
    clearTimeout(id) { timers.delete(id); },
    setInterval() { return nextTimerId++; },
    clearInterval() {},
    setImmediate,
    confirm() { return true; },
    alert() {},
    FormData: class FormData {
        constructor() { this._entries = []; }
        append(k, v) { this._entries.push([k, v]); }
        get(k) { const e = this._entries.find(x => x[0] === k); return e ? e[1] : null; }
    },
    FileReader: class FileReader { readAsDataURL() {} },
    document: {
        getElementById,
        querySelectorAll() { return []; },
        querySelector() { return null; },
        createElement(tag) { return makeElement('created-' + tag); },
        addEventListener(type, fn) { domListeners.push({ type, fn }); },
        removeEventListener() {},
        body: makeElement('body'),
    },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;

sandbox.fetch = async function(url, options) {
    const opts = options || {};
    let parsedBody = opts.body;
    if (typeof parsedBody === 'string') {
        try { parsedBody = JSON.parse(parsedBody); } catch (e) { /* keep raw string */ }
    }
    fetchCalls.push({
        url: String(url),
        method: String(opts.method || 'GET').toUpperCase(),
        headers: opts.headers || {},
        body: parsedBody,
    });
    const spec = fetchHandler ? (await fetchHandler(String(url), opts)) : { status: 200, body: {} };
    const status = spec.status == null ? 200 : spec.status;
    const body = spec.body;
    return {
        ok: status >= 200 && status < 300,
        status,
        text: async () => (typeof body === 'string' ? body : (body == null ? '' : JSON.stringify(body))),
        json: async () => (typeof body === 'string' ? JSON.parse(body) : body),
    };
};

sandbox.__test = {
    fetchCalls,
    getElement: getElementById,
    setFetchHandler(fn) { fetchHandler = fn; },
    async settle() {
        for (let i = 0; i < 6; i++) {
            await new Promise(r => setImmediate(r));
        }
    },
    async runDomContentLoaded() {
        for (const l of domListeners) {
            if (l.type === 'DOMContentLoaded') await l.fn();
        }
    },
    withTimeout(promise, ms = 4000) {
        return new Promise((resolve, reject) => {
            const id = rawSetTimeout(() => reject(new Error('operation timed out after ' + ms + 'ms')), ms);
            Promise.resolve(promise).then(
                val => { rawClearTimeout(id); resolve(val); },
                err => { rawClearTimeout(id); reject(err); }
            );
        });
    },
};

vm.createContext(sandbox);

for (const scriptPath of SCRIPT_PATHS) {
    const code = fs.readFileSync(scriptPath, 'utf8');
    vm.runInContext(code, sandbox, { filename: scriptPath });
}

const wrapped = '(async () => {\n' + SCENARIO + '\n})()';
vm.runInContext(wrapped, sandbox, { filename: 'scenario.js' })
    .then(res => {
        process.stdout.write('\n__RESULT__' + JSON.stringify({ ok: true, data: res === undefined ? null : res }));
    })
    .catch(err => {
        process.stdout.write('\n__RESULT__' + JSON.stringify({ ok: false, error: String((err && err.stack) || err) }));
    });
"""


def run_js(tmp_path: Path, scripts: list, scenario: str) -> dict:
    script_paths = [str((PROJECT_ROOT / s).resolve()) for s in scripts]
    source = (
        HARNESS_TEMPLATE
        .replace("__SCRIPTS_JSON__", json.dumps(script_paths))
        .replace("__SCENARIO_JSON__", json.dumps(scenario))
    )
    script_file = tmp_path / "vm_harness.js"
    script_file.write_text(source, encoding="utf-8")
    try:
        proc = subprocess.run(
            [shutil.which("node"), str(script_file)],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("Frontend JS scenario timed out (possible infinite recursion or hang)")

    stdout = proc.stdout or ""
    assert "__RESULT__" in stdout, f"Node produced no result.\nstdout={stdout}\nstderr={proc.stderr}"
    payload = json.loads(stdout.split("__RESULT__")[-1])
    if not payload["ok"]:
        pytest.fail(f"Frontend JS scenario raised an exception:\n{payload['error']}")
    return payload["data"]


# ---------------------------------------------------------------------------
# API / UI function separation (main: global function name collisions)
# ---------------------------------------------------------------------------

@needs_node
def test_face_login_ui_calls_api_endpoint_exactly_once(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        const distinct = (
            typeof apiLoginWithFace === 'function' &&
            apiLoginWithFace !== loginWithFace
        );
        __test.setFetchHandler(() => ({
            status: 200,
            body: { access_token: 'face-jwt', user: { id: 11, username: 'u11', role: 'student' } }
        }));
        capturedFaceImage = 'ZmFrZV9mYWNlX2ltYWdl';
        await __test.withTimeout(loginWithFace());
        return { distinct, calls: __test.fetchCalls };
        """,
    )
    assert data["distinct"] is True, "apiLoginWithFace missing or aliased to UI loginWithFace"
    login_calls = [c for c in data["calls"] if c["url"].endswith("/api/login-face")]
    assert len(login_calls) == 1
    assert len(data["calls"]) == 1
    assert login_calls[0]["body"]["template_data"] == "ZmFrZV9mYWNlX2ltYWdl"
    assert login_calls[0]["body"]["biometric_type"] == "face"


@needs_node
def test_fingerprint_login_ui_calls_api_endpoint_exactly_once(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        const distinct = (
            typeof apiLoginWithFingerprint === 'function' &&
            apiLoginWithFingerprint !== loginWithFingerprint
        );
        __test.getElement('fingerprintCode').value = 'FP-CODE-4242';
        __test.setFetchHandler(() => ({
            status: 200,
            body: { access_token: 'fp-jwt', user: { id: 12, username: 'u12', role: 'student' } }
        }));
        await __test.withTimeout(loginWithFingerprint());
        return { distinct, calls: __test.fetchCalls };
        """,
    )
    assert data["distinct"] is True
    assert len(data["calls"]) == 1
    assert data["calls"][0]["url"].endswith("/api/login-fingerprint")
    assert data["calls"][0]["body"]["template_data"] == "FP-CODE-4242"


@needs_node
def test_modal_fingerprint_enrollment_posts_to_register_biometric(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        localStorage.setItem('bio_token', 'tok123');
        localStorage.setItem('bio_user', JSON.stringify({ id: 21, username: 'stud', role: 'student' }));
        __test.getElement('modalFingerprintCode').value = 'MODAL-FP-987';
        const distinct = (
            typeof apiRegisterBiometric === 'function' &&
            apiRegisterBiometric !== registerBiometric
        );
        __test.setFetchHandler((url) => {
            if (url.includes('/api/register-biometric')) return { status: 200, body: { id: 1 } };
            if (url.includes('/api/profile/biometrics')) return { status: 200, body: [] };
            return { status: 200, body: {} };
        });
        await __test.withTimeout(submitFingerprintBiometric());
        await __test.settle();
        const regCalls = __test.fetchCalls.filter(c => c.url.includes('/api/register-biometric'));
        return { distinct, regCalls };
        """,
    )
    assert data["distinct"] is True
    assert len(data["regCalls"]) == 1
    assert data["regCalls"][0]["body"] == {
        "user_id": 21,
        "biometric_type": "fingerprint",
        "template_data": "MODAL-FP-987",
    }


@needs_node
def test_registration_omits_role_and_enrolls_selected_fingerprint(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        __test.getElement('fullName').value = 'New Person';
        __test.getElement('username').value = 'newperson';
        __test.getElement('email').value = 'new@example.com';
        __test.getElement('password').value = 'secret123';
        // Also set #role to admin if present (simulates DOM tampering).
        __test.getElement('role').value = 'admin';
        regBiometricTypes = ['fingerprint'];
        __test.getElement('regFingerprintCode').value = 'FP-REG-55';
        __test.setFetchHandler((url) => {
            if (url.includes('/api/register-biometric')) return { status: 200, body: { id: 1 } };
            if (url.endsWith('/api/register')) {
                return { status: 201, body: { access_token: 't', user: { id: 55, username: 'newperson', role: 'student' } } };
            }
            return { status: 200, body: {} };
        });
        await __test.withTimeout(handleRegister({ preventDefault() {} }));
        await __test.settle();
        return { calls: __test.fetchCalls };
        """,
    )
    register_calls = [c for c in data["calls"] if c["url"].endswith("/api/register")]
    assert len(register_calls) == 1
    assert "role" not in register_calls[0]["body"], "Client sent a role field to public /api/register"

    bio_calls = [c for c in data["calls"] if c["url"].endswith("/api/register-biometric")]
    assert len(bio_calls) == 1
    assert bio_calls[0]["body"]["user_id"] == 55
    assert bio_calls[0]["body"]["biometric_type"] == "fingerprint"
    assert bio_calls[0]["body"]["template_data"] == "FP-REG-55"


@needs_node
def test_registration_rejects_over_72_byte_utf8_password_client_side(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        __test.getElement('fullName').value = 'Uni User';
        __test.getElement('username').value = 'uniuser';
        __test.getElement('email').value = 'uni@example.com';
        __test.getElement('password').value = 'é'.repeat(40); // 40 chars, 80 UTF-8 bytes
        __test.setFetchHandler(() => ({ status: 201, body: { access_token: 't', user: { id: 1 } } }));
        await handleRegister({ preventDefault() {} });
        return { callCount: __test.fetchCalls.length };
        """,
    )
    assert data["callCount"] == 0


# ---------------------------------------------------------------------------
# DOM event handling & XSS escaping
# ---------------------------------------------------------------------------

@needs_node
def test_select_login_option_works_without_implicit_global_event(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        selectLoginOption('face');
        selectLoginOption('unknown-panel');
        return {
            faceActive: __test.getElement('face-login').classList.contains('active'),
            current: currentLoginMethod,
        };
        """,
    )
    assert data["faceActive"] is True
    assert data["current"] == "face"


@needs_node
def test_show_message_escapes_html_and_whitelists_alert_type(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        showMessage('<img src=x onerror="window.__pwned=1">', 'success" onclick="window.__pwned=2');
        const hostile = __test.getElement('message').innerHTML;
        showMessage('Saved', 'success');
        const okHtml = __test.getElement('message').innerHTML;
        return { hostile, okHtml };
        """,
    )
    assert "<img" not in data["hostile"]
    assert "&lt;img" in data["hostile"]
    assert 'onclick="window.__pwned=2' not in data["hostile"]
    assert "alert-info" in data["hostile"]
    assert "alert-success" in data["okHtml"]


@needs_node
def test_render_profile_escapes_user_fields(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        renderProfile({
            id: 1,
            full_name: '<img src=x onerror="window.__pwned=1">',
            username: '<script>window.__pwned=2</script>',
            email: 'a"onmouseover="window.__pwned=3',
            role: 'student',
            is_active: 1,
        });
        return {
            info: __test.getElement('profileInfo').innerHTML,
            badge: __test.getElement('roleBadge').innerHTML,
        };
        """,
    )
    combined = data["info"] + data["badge"]
    assert "<img src=x" not in combined
    assert "<script>" not in combined
    assert 'onmouseover="window.__pwned=3"' not in combined
    assert "&lt;img" in data["info"]
    assert "&lt;script&gt;" in data["info"]


@needs_node
def test_biometric_list_escapes_biometric_type(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js", "frontend/js/auth.js"],
        r"""
        __test.setFetchHandler(() => ({
            status: 200,
            body: [{ biometric_type: '<img src=x onerror=alert(1)>', created_at: '2026-01-01T00:00:00+00:00' }]
        }));
        await loadBiometricList();
        return { html: __test.getElement('biometricList').innerHTML };
        """,
    )
    assert "<img src=x" not in data["html"]
    assert "&lt;" in data["html"]


# ---------------------------------------------------------------------------
# Admin panel: XSS, resilient dashboard loading, error formatting, settings
# ---------------------------------------------------------------------------

ADMIN_SCRIPTS = ["frontend/js/api.js", "frontend/js/auth.js", "frontend/js/admin.js"]


@needs_node
def test_admin_users_view_modal_and_actions_escape_html(tmp_path):
    data = run_js(
        tmp_path,
        ADMIN_SCRIPTS,
        r"""
        __test.setFetchHandler((url) => {
            if (url.includes('/admin/users/3')) {
                return {
                    status: 200,
                    body: {
                        id: 3,
                        username: 'u3',
                        full_name: '<img src=x onerror="window.__pwned=1">',
                        email: '<b>mail</b>',
                        role: 'student',
                        is_active: 1,
                        created_at: null,
                    },
                };
            }
            if (url.includes('/admin/users')) {
                return {
                    status: 200,
                    body: {
                        total: 1,
                        users: [{
                            id: 3,
                            username: '<img src=x onerror="window.__pwned=2">',
                            full_name: '<script>window.__pwned=3</script>',
                            email: 'u3@example.com',
                            role: 'student',
                            is_active: 1,
                        }],
                    },
                };
            }
            if (url.includes('/admin/actions')) {
                return {
                    status: 200,
                    body: [{
                        id: 1,
                        admin_id: 1,
                        action: '<script>window.__pwned=4</script>',
                        target_user_id: 3,
                        details: '<img src=x onerror="window.__pwned=5">',
                        created_at: '2026-01-01T00:00:00+00:00',
                    }],
                };
            }
            return { status: 200, body: {} };
        });

        await loadUsers();
        const usersHtml = __test.getElement('usersTable').innerHTML;
        await viewUser(3);
        const modalHtml = __test.getElement('userModalBody').innerHTML;
        await loadAdminActions();
        const actionsHtml = __test.getElement('actionsTable').innerHTML;
        return { usersHtml, modalHtml, actionsHtml };
        """,
    )
    users_html = data["usersHtml"]
    assert "<img src=x" not in users_html and "<script>" not in users_html
    assert "&lt;img" in users_html

    modal_html = data["modalHtml"]
    assert "<img src=x" not in modal_html and "<b>mail</b>" not in modal_html
    assert "&lt;img" in modal_html

    actions_html = data["actionsHtml"]
    assert "<script>" not in actions_html and "<img src=x" not in actions_html
    assert "&lt;script&gt;" in actions_html and "&lt;img" in actions_html


@needs_node
def test_admin_dashboard_populates_users_without_limit_1000_and_with_failing_summaries(tmp_path):
    data = run_js(
        tmp_path,
        ADMIN_SCRIPTS,
        r"""
        __test.setFetchHandler((url) => {
            if (url.includes('/admin/users')) {
                return {
                    status: 200,
                    body: {
                        total: 7,
                        users: [{ id: 1, username: 'alice', full_name: 'Alice', email: 'a@x.com', role: 'student', is_active: 1 }],
                    },
                };
            }
            if (url.includes('/admin/attendance')) {
                if (url.includes('limit=1000')) {
                    return {
                        status: 422,
                        body: { detail: [{ loc: ['query', 'limit'], msg: 'Input should be less than or equal to 500' }] },
                    };
                }
                return { status: 200, body: { records: [] } };
            }
            if (url.includes('/api/attendance/summary')) {
                return { status: 500, body: { detail: 'summary unavailable' } };
            }
            if (url.includes('/admin/biometrics/summary')) {
                return { status: 200, body: { total: 11 } };
            }
            return { status: 200, body: {} };
        });
        await __test.withTimeout(loadAdminDashboard());
        await __test.settle();
        return {
            urls: __test.fetchCalls.map(c => c.url),
            usersHtml: __test.getElement('usersTable').innerHTML,
            totalUsers: String(__test.getElement('totalUsers').textContent),
            bioCount: String(__test.getElement('biometricCount').textContent),
        };
        """,
    )
    assert all("limit=1000" not in u for u in data["urls"])
    assert "alice" in data["usersHtml"], "Users table was not rendered when summary endpoints failed"
    assert data["totalUsers"] == "7"
    assert data["bioCount"] == "11"


@needs_node
def test_api_error_422_detail_array_produces_readable_message(tmp_path):
    data = run_js(
        tmp_path,
        ["frontend/js/api.js"],
        r"""
        __test.setFetchHandler(() => ({
            status: 422,
            body: { detail: [{ loc: ['body', 'password'], msg: 'Password exceeds 72 bytes', type: 'value_error' }] }
        }));
        let message = '';
        try {
            await apiRequest('POST', '/api/register', { password: 'x'.repeat(80) });
        } catch (e) {
            message = e.message;
        }
        return { message };
        """,
    )
    assert "[object Object]" not in data["message"]
    assert "Password exceeds 72 bytes" in data["message"]


@needs_node
def test_save_settings_persists_thresholds_to_server(tmp_path):
    data = run_js(
        tmp_path,
        ADMIN_SCRIPTS,
        r"""
        __test.getElement('faceThreshold').value = '0.35';
        __test.getElement('fpThreshold').value = '0.8';
        __test.setFetchHandler(() => ({
            status: 200,
            body: { face_threshold: 0.35, fingerprint_threshold: 0.8 },
        }));
        await __test.withTimeout(saveSettings());
        await __test.settle();
        const puts = __test.fetchCalls.filter(c => c.url.includes('/admin/settings') && c.method === 'PUT');
        return { puts, msgHtml: __test.getElement('message').innerHTML };
        """,
    )
    assert len(data["puts"]) == 1, "saveSettings did not send PUT /admin/settings"
    assert data["puts"][0]["body"] == {"face_threshold": 0.35, "fingerprint_threshold": 0.8}
    assert "saved" in data["msgHtml"].lower()


@needs_node
def test_admin_page_does_not_run_student_dashboard_loader(tmp_path):
    data = run_js(
        tmp_path,
        ADMIN_SCRIPTS,
        r"""
        __test.setFetchHandler((url) => {
            if (url.includes('/admin/users')) {
                return { status: 200, body: { total: 1, users: [] } };
            }
            if (url.includes('/admin/biometrics/summary')) return { status: 200, body: { total: 0 } };
            if (url.includes('/api/attendance/summary')) return { status: 200, body: { total: 0 } };
            return { status: 200, body: { records: [] } };
        });
        // Simulate loading admin.html with an authenticated admin session.
        __test.getElement('userInfo').textContent = '';
        localStorage.setItem('bio_token', 'admintok');
        localStorage.setItem('bio_user', JSON.stringify({ id: 1, full_name: 'Admin', role: 'admin' }));
        window.location.pathname = '/static/admin.html';
        await __test.runDomContentLoaded();
        await __test.settle();
        return {
            profileHtml: __test.getElement('profileInfo').innerHTML,
            attendanceCalls: __test.fetchCalls.filter(c => c.url.includes('/api/attendance/my')).length,
            bioListCalls: __test.fetchCalls.filter(c => c.url.includes('/api/profile/biometrics')).length,
        };
        """,
    )
    assert data["profileHtml"] == ""
    assert data["attendanceCalls"] == 0
    assert data["bioListCalls"] == 0


# ---------------------------------------------------------------------------
# Static checks (no Node required)
# ---------------------------------------------------------------------------

def test_static_frontend_and_startup_files():
    register_html = (PROJECT_ROOT / "frontend" / "register.html").read_text(encoding="utf-8")
    assert 'id="role"' not in register_html

    dashboard_html = (PROJECT_ROOT / "frontend" / "dashboard.html").read_text(encoding="utf-8")
    assert "face.js" not in dashboard_html
    assert not (PROJECT_ROOT / "frontend" / "js" / "face.js").exists()

    index_html = (PROJECT_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "selectLoginOption('password', this)" in index_html
    assert "selectLoginOption('face', this)" in index_html
    assert "selectLoginOption('fingerprint', this)" in index_html

    reqs = (PROJECT_ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8")
    assert "opencv-python" in reqs and "<5" in reqs

    run_py = (PROJECT_ROOT / "run.py").read_text(encoding="utf-8")
    assert "127.0.0.1" in run_py
    assert '"--host", "0.0.0.0"' not in run_py
    assert "reload_enabled" in run_py

    run_bat = (PROJECT_ROOT / "run.bat").read_text(encoding="utf-8")
    assert 'if "%HOST%"=="" set "HOST=127.0.0.1"' in run_bat
    assert "RELOAD_FLAG" in run_bat
