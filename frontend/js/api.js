const API_BASE = (function () {
    const loc = window.location;
    if (loc.protocol === 'http:' || loc.protocol === 'https:') {
        // Same origin when served by the backend (or already on port 8000).
        if ((loc.pathname && loc.pathname.startsWith('/static/')) || loc.port === '8000') {
            return loc.origin;
        }
        if (loc.hostname === 'localhost' || loc.hostname === '127.0.0.1') {
            return loc.protocol + '//127.0.0.1:8000';
        }
        return loc.origin;
    }
    return 'http://127.0.0.1:8000';
})();

function escapeHtml(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function getToken() {
    return localStorage.getItem('bio_token') || sessionStorage.getItem('bio_token');
}

function setToken(token, remember) {
    if (remember) {
        localStorage.setItem('bio_token', token);
    } else {
        sessionStorage.setItem('bio_token', token);
    }
}

function clearToken() {
    localStorage.removeItem('bio_token');
    sessionStorage.removeItem('bio_token');
}

function getStoredUser() {
    const u = localStorage.getItem('bio_user') || sessionStorage.getItem('bio_user');
    if (!u) return null;
    try {
        return JSON.parse(u);
    } catch (e) {
        clearStoredUser();
        return null;
    }
}

function setStoredUser(user, remember) {
    const str = JSON.stringify(user);
    if (remember) {
        localStorage.setItem('bio_user', str);
    } else {
        sessionStorage.setItem('bio_user', str);
    }
}

function clearStoredUser() {
    localStorage.removeItem('bio_user');
    sessionStorage.removeItem('bio_user');
}

function _formatApiError(data, status) {
    if (data && typeof data.detail === 'string' && data.detail.trim()) {
        return data.detail;
    }
    if (data && Array.isArray(data.detail) && data.detail.length > 0) {
        const msgs = data.detail.map(item => {
            if (item && typeof item.msg === 'string') {
                const field = Array.isArray(item.loc) ? item.loc.filter(x => x !== 'body').join('.') : '';
                return field ? `${field}: ${item.msg}` : item.msg;
            }
            return String(item);
        });
        return msgs.join('; ');
    }
    return `HTTP ${status}: Request failed`;
}

async function apiRequest(method, path, body, isFormData) {
    const token = getToken();
    const headers = {};
    if (token) {
        headers['Authorization'] = `Bearer ${token}`;
    }
    if (body && !isFormData) {
        headers['Content-Type'] = 'application/json';
    }

    const config = {
        method: method.toUpperCase(),
        headers: headers,
    };

    if (body) {
        config.body = isFormData ? body : JSON.stringify(body);
    }

    let response;
    try {
        response = await fetch(`${API_BASE}${path}`, config);
    } catch (error) {
        throw new Error('Cannot connect to server. Make sure the backend is running on port 8000.');
    }

    const text = await response.text();
    let data = null;
    if (text) {
        try {
            data = JSON.parse(text);
        } catch (e) {
            data = null;
        }
    }

    if (!response.ok) {
        throw new Error(_formatApiError(data, response.status));
    }

    return data;
}

async function loginUser(username, password) {
    return apiRequest('POST', '/api/login', { username, password });
}

async function registerUser(userData) {
    return apiRequest('POST', '/api/register', userData);
}

async function apiLoginWithFace(faceImageB64) {
    return apiRequest('POST', '/api/login-face', {
        biometric_type: 'face',
        template_data: faceImageB64,
    });
}

async function apiLoginWithFingerprint(fpCode) {
    return apiRequest('POST', '/api/login-fingerprint', {
        biometric_type: 'fingerprint',
        template_data: fpCode,
    });
}

async function apiRegisterBiometric(userId, type, data) {
    return apiRequest('POST', '/api/register-biometric', {
        user_id: userId,
        biometric_type: type,
        template_data: data,
    });
}

async function getProfile() {
    return apiRequest('GET', '/api/profile');
}

async function getMyBiometrics() {
    return apiRequest('GET', '/api/profile/biometrics');
}

async function recordAttendance(userId, method, status) {
    return apiRequest('POST', '/api/attendance/log', {
        user_id: userId,
        method: method,
        status: status || 'present',
    });
}

async function getMyAttendance(limit) {
    return apiRequest('GET', `/api/attendance/my?limit=${limit || 50}`);
}

async function getAttendanceSummary(dateStr) {
    const q = dateStr ? `?date_str=${encodeURIComponent(dateStr)}` : '';
    return apiRequest('GET', `/api/attendance/summary${q}`);
}

async function getBiometricSummary() {
    return apiRequest('GET', '/admin/biometrics/summary');
}

async function getAdminSettings() {
    return apiRequest('GET', '/admin/settings');
}

async function updateAdminSettings(faceThreshold, fingerprintThreshold) {
    return apiRequest('PUT', '/admin/settings', {
        face_threshold: parseFloat(faceThreshold),
        fingerprint_threshold: parseFloat(fingerprintThreshold),
    });
}

async function adminGetUsers(search) {
    const q = search ? `?search=${encodeURIComponent(search)}` : '';
    return apiRequest('GET', `/admin/users${q}`);
}

async function adminGetUser(userId) {
    return apiRequest('GET', `/admin/users/${userId}`);
}

async function adminToggleUserStatus(userId) {
    return apiRequest('PUT', `/admin/users/${userId}/toggle-status`);
}

async function adminChangeRole(userId, newRole) {
    const formData = new FormData();
    formData.append('new_role', newRole);
    return apiRequest('PUT', `/admin/users/${userId}/role`, formData, true);
}

async function adminDeleteUser(userId) {
    return apiRequest('DELETE', `/admin/users/${userId}`);
}

async function adminGetAttendance(limit) {
    return apiRequest('GET', `/admin/attendance?limit=${limit || 100}`);
}

async function adminGetActions(limit) {
    return apiRequest('GET', `/admin/actions?limit=${limit || 50}`);
}
