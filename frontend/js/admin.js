document.addEventListener('DOMContentLoaded', function() {
    const token = getToken();
    const user = getStoredUser();
    if (!token) {
        window.location.href = 'index.html';
        return;
    }
    if (!user || user.role !== 'admin') {
        window.location.href = 'dashboard.html';
        return;
    }

    const userEl = document.getElementById('userInfo');
    if (userEl) userEl.textContent = `${user.full_name} (Admin)`;

    loadAdminDashboard();
});

function _setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
}

async function loadAdminDashboard() {
    // Always load the users table independently of stat-card requests.
    loadUsers();

    const today = new Date().toISOString().split('T')[0];
    const results = await Promise.allSettled([
        adminGetUsers(),
        getAttendanceSummary(today),
        getBiometricSummary(),
    ]);

    const [usersResult, summaryResult, bioResult] = results;

    if (usersResult.status === 'fulfilled') {
        _setText('totalUsers', usersResult.value.total || 0);
    }

    if (summaryResult.status === 'fulfilled') {
        _setText('todayAttendance', summaryResult.value.total || 0);
    } else {
        _setText('todayAttendance', '–');
        console.warn('Could not load attendance summary:', summaryResult.reason);
    }

    if (bioResult.status === 'fulfilled') {
        _setText('biometricCount', bioResult.value.total || 0);
    } else {
        _setText('biometricCount', '–');
        console.warn('Could not load biometric summary:', bioResult.reason);
    }

    if (results.some(r => r.status === 'rejected')) {
        showMessage('Some dashboard statistics could not be loaded.', 'info');
    }
}

async function loadUsers() {
    const container = document.getElementById('usersTable');
    if (!container) return;

    const searchEl = document.getElementById('userSearch');
    const search = searchEl && searchEl.value ? searchEl.value.trim() : '';
    container.innerHTML = '<div class="loading"></div>';

    try {
        const result = await adminGetUsers(search);

        if (!result.users || result.users.length === 0) {
            container.innerHTML = '<p style="color:#888;text-align:center;padding:20px">No users found.</p>';
            return;
        }

        let html = '<table><thead><tr><th>ID</th><th>Username</th><th>Full Name</th><th>Email</th><th>Role</th><th>Status</th><th>Actions</th></tr></thead><tbody>';
        result.users.forEach(u => {
            const uid = Number(u.id);
            html += `<tr>
                <td>${uid}</td>
                <td>${escapeHtml(u.username)}</td>
                <td>${escapeHtml(u.full_name)}</td>
                <td>${escapeHtml(u.email)}</td>
                <td><span class="badge ${u.role === 'admin' ? 'badge-admin' : 'badge-student'}">${escapeHtml(u.role)}</span></td>
                <td><span class="badge ${u.is_active ? 'badge-active' : 'badge-inactive'}">${u.is_active ? 'Active' : 'Inactive'}</span></td>
                <td>
                    <button onclick="viewUser(${uid})" class="btn btn-secondary" style="padding:6px 12px;font-size:0.8rem">View</button>
                    <button onclick="toggleUserStatus(${uid})" class="btn ${u.is_active ? 'btn-danger' : 'btn-success'}" style="padding:6px 12px;font-size:0.8rem">${u.is_active ? 'Deactivate' : 'Activate'}</button>
                    <button onclick="deleteUser(${uid})" class="btn btn-danger" style="padding:6px 12px;font-size:0.8rem">Delete</button>
                </td>
            </tr>`;
        });
        html += '</tbody></table>';
        container.innerHTML = html;
    } catch (err) {
        container.innerHTML = `<p style="color:#e74c3c">Error: ${escapeHtml(err.message)}</p>`;
    }
}

function searchUsers() {
    loadUsers();
}

async function viewUser(userId) {
    const modal = document.getElementById('userModal');
    const title = document.getElementById('userModalTitle');
    const body = document.getElementById('userModalBody');
    if (!modal || !body) return;

    title.textContent = 'Loading...';
    body.innerHTML = '<div class="loading"></div>';
    modal.classList.remove('hidden');

    try {
        const user = await adminGetUser(userId);
        const uid = Number(user.id);
        title.textContent = `User: ${user.full_name}`;
        body.innerHTML = `
            <div style="margin-bottom:15px"><strong style="color:#aaa">ID:</strong> <span style="color:#fff">${uid}</span></div>
            <div style="margin-bottom:15px"><strong style="color:#aaa">Username:</strong> <span style="color:#fff">${escapeHtml(user.username)}</span></div>
            <div style="margin-bottom:15px"><strong style="color:#aaa">Email:</strong> <span style="color:#fff">${escapeHtml(user.email)}</span></div>
            <div style="margin-bottom:15px"><strong style="color:#aaa">Full Name:</strong> <span style="color:#fff">${escapeHtml(user.full_name)}</span></div>
            <div style="margin-bottom:15px"><strong style="color:#aaa">Role:</strong> <span class="badge ${user.role === 'admin' ? 'badge-admin' : 'badge-student'}">${escapeHtml(user.role)}</span></div>
            <div style="margin-bottom:15px"><strong style="color:#aaa">Status:</strong> <span class="badge ${user.is_active ? 'badge-active' : 'badge-inactive'}">${user.is_active ? 'Active' : 'Inactive'}</span></div>
            <div style="margin-bottom:15px"><strong style="color:#aaa">Created:</strong> <span style="color:#fff">${user.created_at ? new Date(user.created_at).toLocaleString() : 'Unknown'}</span></div>
            <hr style="border-color:rgba(255,255,255,0.1);margin:20px 0">
            <h3 style="margin-bottom:15px">Change Role</h3>
            <div style="display:flex;gap:10px">
                <select id="roleSelect" style="flex:1;padding:10px;background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.15);border-radius:8px;color:#fff">
                    <option value="student" ${user.role === 'student' ? 'selected' : ''}>Student</option>
                    <option value="admin" ${user.role === 'admin' ? 'selected' : ''}>Admin</option>
                </select>
                <button onclick="changeUserRole(${uid})" class="btn btn-primary">Update Role</button>
            </div>
        `;
    } catch (err) {
        body.innerHTML = `<p style="color:#e74c3c">Error: ${escapeHtml(err.message)}</p>`;
    }
}

function closeUserModal() {
    const modal = document.getElementById('userModal');
    if (modal) modal.classList.add('hidden');
}

async function toggleUserStatus(userId) {
    if (!confirm('Are you sure you want to toggle this user\'s status?')) return;
    try {
        const result = await adminToggleUserStatus(userId);
        showMessage(result.message, 'success');
        loadUsers();
    } catch (err) {
        showMessage(err.message, 'error');
    }
}

async function changeUserRole(userId) {
    const select = document.getElementById('roleSelect');
    if (!select) return;
    const newRole = select.value;
    try {
        const result = await adminChangeRole(userId, newRole);
        showMessage(result.message, 'success');
        closeUserModal();
        loadUsers();
    } catch (err) {
        showMessage(err.message, 'error');
    }
}

async function deleteUser(userId) {
    if (!confirm('Are you sure you want to permanently delete this user? This action cannot be undone.')) return;
    try {
        const result = await adminDeleteUser(userId);
        showMessage(result.message, 'success');
        loadUsers();
        loadAdminDashboard();
    } catch (err) {
        showMessage(err.message, 'error');
    }
}

function switchAdminTab(tab, btn) {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
    if (btn) btn.classList.add('active');
    const panel = document.getElementById(`admin-${tab}`);
    if (panel) panel.classList.add('active');

    if (tab === 'attendance') loadAdminAttendance();
    if (tab === 'actions') loadAdminActions();
    if (tab === 'settings') loadAdminSettings();
}

async function loadAdminAttendance() {
    const container = document.getElementById('attendanceTable');
    if (!container) return;
    container.innerHTML = '<div class="loading"></div>';

    try {
        const result = await adminGetAttendance(200);
        if (!result.records || result.records.length === 0) {
            container.innerHTML = '<p style="color:#888;text-align:center;padding:20px">No attendance records.</p>';
            return;
        }

        let html = '<table><thead><tr><th>ID</th><th>User ID</th><th>Date/Time</th><th>Method</th><th>Status</th></tr></thead><tbody>';
        result.records.forEach(r => {
            const dtObj = r.timestamp ? new Date(r.timestamp) : null;
            const dt = dtObj && !isNaN(dtObj.getTime()) ? dtObj.toLocaleString() : 'Unknown';
            const methodIcons = { face: '👤', fingerprint: '🖐️', web_manual: '🌐' };
            const icon = methodIcons[r.method] || '📋';
            html += `<tr>
                <td>${Number(r.id)}</td>
                <td>${Number(r.user_id)}</td>
                <td>${escapeHtml(dt)}</td>
                <td>${icon} ${escapeHtml(r.method)}</td>
                <td><span class="badge badge-active">${escapeHtml(r.status)}</span></td>
            </tr>`;
        });
        html += '</tbody></table>';
        container.innerHTML = html;
    } catch (err) {
        container.innerHTML = `<p style="color:#e74c3c">Error: ${escapeHtml(err.message)}</p>`;
    }
}

async function loadAdminActions() {
    const container = document.getElementById('actionsTable');
    if (!container) return;
    container.innerHTML = '<div class="loading"></div>';

    try {
        const actions = await adminGetActions(100);
        if (!actions || actions.length === 0) {
            container.innerHTML = '<p style="color:#888;text-align:center;padding:20px">No admin actions recorded.</p>';
            return;
        }

        let html = '<table><thead><tr><th>ID</th><th>Admin ID</th><th>Action</th><th>Target User</th><th>Details</th><th>Date</th></tr></thead><tbody>';
        actions.forEach(a => {
            const dtObj = a.created_at ? new Date(a.created_at) : null;
            const dt = dtObj && !isNaN(dtObj.getTime()) ? dtObj.toLocaleString() : 'Unknown';
            html += `<tr>
                <td>${Number(a.id)}</td>
                <td>${Number(a.admin_id)}</td>
                <td><span class="badge badge-student">${escapeHtml(a.action)}</span></td>
                <td>${a.target_user_id != null ? Number(a.target_user_id) : '-'}</td>
                <td>${escapeHtml(a.details || '-')}</td>
                <td>${escapeHtml(dt)}</td>
            </tr>`;
        });
        html += '</tbody></table>';
        container.innerHTML = html;
    } catch (err) {
        container.innerHTML = `<p style="color:#e74c3c">Error: ${escapeHtml(err.message)}</p>`;
    }
}

function _applySettingsToInputs(settings) {
    const faceSlider = document.getElementById('faceThreshold');
    const fpSlider = document.getElementById('fpThreshold');
    if (faceSlider && settings.face_threshold != null) {
        faceSlider.value = settings.face_threshold;
        _setText('faceThresholdVal', parseFloat(faceSlider.value).toFixed(2));
    }
    if (fpSlider && settings.fingerprint_threshold != null) {
        fpSlider.value = settings.fingerprint_threshold;
        _setText('fpThresholdVal', parseFloat(fpSlider.value).toFixed(2));
    }
}

async function loadAdminSettings() {
    try {
        const settings = await getAdminSettings();
        _applySettingsToInputs(settings);
    } catch (err) {
        showMessage(err.message, 'error');
    }
}

async function saveSettings() {
    const faceEl = document.getElementById('faceThreshold');
    const fpEl = document.getElementById('fpThreshold');
    if (!faceEl || !fpEl) return;
    try {
        const settings = await updateAdminSettings(faceEl.value, fpEl.value);
        _applySettingsToInputs(settings);
        showMessage('Settings saved and applied on the server', 'success');
    } catch (err) {
        showMessage(err.message, 'error');
    }
}

document.addEventListener('DOMContentLoaded', function() {
    const faceSlider = document.getElementById('faceThreshold');
    const fpSlider = document.getElementById('fpThreshold');
    if (faceSlider) {
        faceSlider.addEventListener('input', function() {
            _setText('faceThresholdVal', parseFloat(this.value).toFixed(2));
        });
    }
    if (fpSlider) {
        fpSlider.addEventListener('input', function() {
            _setText('fpThresholdVal', parseFloat(this.value).toFixed(2));
        });
    }
});
