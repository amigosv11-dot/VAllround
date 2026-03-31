/**
 * VAllround Dashboard v3.0 — Логика фронтенда
 * Автообновление каждые 30 секунд
 */

// === КОНФИГУРАЦИЯ ===
const CONFIG = {
    // API-адрес (через VPN). При локальной разработке — localhost
    apiBase: window.location.hostname === 'localhost' 
        ? 'http://localhost:8000' 
        : `http://${window.location.hostname}:8000`,
    apiKey: 'vallround-api-key-2026',
    refreshInterval: 30000, // 30 секунд
};

// === СПЛЭШ-ЭКРАН (Нейро-Стиль) ===
function initSplash() {
    const splash = document.getElementById('splashScreen');
    const logo = document.getElementById('splashLogo');
    const dotsContainer = document.getElementById('splashDots');

    // Собираем синапсы вокруг узла
    for (let i = 0; i < 40; i++) {
        const dot = document.createElement('div');
        dot.className = 'dot';
        const size = Math.random() * 6 + 4;
        dot.style.width = `${size}px`;
        dot.style.height = `${size}px`;
        dot.style.left = `50%`;
        dot.style.top = `50%`;
        
        const duration = Math.random() * 2 + 1.5;
        dot.style.transition = `all ${duration}s cubic-bezier(0.25, 0.46, 0.45, 0.94)`;
        
        dotsContainer.appendChild(dot);

        // 'Разлет' нейронных связей
        setTimeout(() => {
            const angle = Math.random() * Math.PI * 2;
            const distance = Math.random() * 300 + 50;
            const tx = Math.cos(angle) * distance;
            const ty = Math.sin(angle) * distance;
            
            dot.style.transform = `translate(${tx}px, ${ty}px) scale(${Math.random() > 0.5 ? 1.5 : 0.5})`;
            dot.style.opacity = '0';
        }, 50);
    }

    // Последовательность анимации
    setTimeout(() => {
        logo.classList.add('transforming');
        
        // Показываем Ядро Нейрона
        const core = document.createElement('div');
        core.className = 'terminal-prompt';
        core.innerHTML = '✦'; // Нейро-ядро вместо терминала
        logo.parentElement.appendChild(core);
        
        setTimeout(() => core.classList.add('show'), 100);
    }, 1200);

    // Скрываем сплэш
    setTimeout(() => {
        splash.style.transition = 'opacity 0.8s ease, visibility 0.8s';
        splash.style.opacity = '0';
        splash.style.visibility = 'hidden';
    }, 2800);
}

// === УТИЛИТЫ ===
async function apiFetch(endpoint, options = {}) {
    const url = `${CONFIG.apiBase}${endpoint}`;
    const headers = {
        'Content-Type': 'application/json',
        'X-Api-Key': CONFIG.apiKey,
        ...(options.headers || {}),
    };
    try {
        const res = await fetch(url, { ...options, headers });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    } catch (err) {
        console.error(`[API] Ошибка ${endpoint}:`, err);
        return null;
    }
}

function formatTime(isoString) {
    if (!isoString) return '—';
    const d = new Date(isoString);
    return d.toLocaleString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function formatDate(isoString) {
    if (!isoString) return '—';
    const d = new Date(isoString);
    return d.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function setConnected(isConnected) {
    const dot = document.querySelector('#connectionStatus .status-dot');
    const text = document.querySelector('#connectionStatus span:last-child');
    if (isConnected) {
        dot.classList.add('online');
        text.textContent = 'Подключён';
    } else {
        dot.classList.remove('online');
        text.textContent = 'Нет связи';
    }
}

// === НАВИГАЦИЯ ===
let currentPage = 'overview';
let currentConversationId = null;

document.querySelectorAll('.nav-link').forEach(link => {
    link.addEventListener('click', (e) => {
        e.preventDefault();
        const page = link.dataset.page;
        switchPage(page);
    });
});

function switchPage(page) {
    currentPage = page;

    // Обновить активную ссылку
    document.querySelectorAll('.nav-link').forEach(l => l.classList.remove('active'));
    document.querySelector(`[data-page="${page}"]`)?.classList.add('active');

    // Показать страницу
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    document.getElementById(`page-${page}`)?.classList.add('active');

    // Заголовок
    const titles = {
        overview: 'Обзор системы',
        tasks: 'Управление задачами',
        chat: 'Чат с AI',
        history: 'История событий',
        database: 'База данных',
    };
    document.getElementById('pageTitle').textContent = titles[page] || page;

    // Загрузить данные для страницы
    loadPageData(page);
}

function loadPageData(page) {
    switch (page) {
        case 'overview': loadOverview(); break;
        case 'tasks': loadTasks(); break;
        case 'chat': loadConversations(); break;
        case 'history': loadHistory(); break;
        case 'database': loadCollections(); break;
        case 'models': loadModels(); break;
    }
}

// === ОБЗОР ===
async function loadOverview() {
    const data = await apiFetch('/api/dashboard');
    if (!data) {
        setConnected(false);
        return;
    }
    setConnected(true);

    // Карточки ВМ
    const grid = document.getElementById('vmGrid');
    const vms = data.vms || {};
    grid.innerHTML = '';

    for (const [name, info] of Object.entries(vms)) {
        let statusClass = 'offline';
        let statusText = 'Оффлайн';
        let emoji = '🔴';

        if (info.health) {
            statusClass = 'online';
            statusText = `Uptime ${Math.floor((info.health.uptime_seconds || 0) / 60)}м`;
            emoji = '🟢';
        } else if (info.ping) {
            statusClass = 'partial';
            statusText = 'Ping OK';
            emoji = '🟡';
        }

        grid.innerHTML += `
            <div class="vm-card ${statusClass}">
                <div class="vm-name">
                    ${emoji} ${name.toUpperCase()}
                    <span class="vm-status-badge ${statusClass}">${statusText}</span>
                </div>
                <div class="vm-role">${info.role || '—'}</div>
                <span class="vm-ip">${info.ip || '—'}</span>
            </div>
        `;
    }

    // Статистика
    const summary = data.summary || {};
    document.getElementById('statOnline').textContent = summary.online || 0;
    document.getElementById('statTasks').textContent = summary.total || 0;

    // Загрузить последние события
    const historyData = await apiFetch('/api/history?limit=5');
    const eventsList = document.getElementById('recentEvents');
    if (historyData && historyData.events && historyData.events.length > 0) {
        eventsList.innerHTML = historyData.events.map(ev => `
            <div class="event-item">
                <div class="event-icon ${ev.type === 'task_error' ? 'error' : 'success'}">
                    ${ev.type === 'task_error' ? '❌' : '✅'}
                </div>
                <div class="event-text">${ev.type}: ${JSON.stringify(ev.details || {}).slice(0, 80)}</div>
                <div class="event-time">${formatTime(ev.timestamp)}</div>
            </div>
        `).join('');
    } else {
        eventsList.innerHTML = '<div class="empty-state">Нет событий</div>';
    }
}

// === ЗАДАЧИ ===
async function loadTasks() {
    const data = await apiFetch('/api/tasks');
    const tbody = document.getElementById('tasksBody');

    if (!data || !data.tasks || data.tasks.length === 0) {
        tbody.innerHTML = '<tr><td colspan="5" class="empty-state">Нет задач</td></tr>';
        return;
    }

    tbody.innerHTML = data.tasks.map(t => `
        <tr>
            <td style="font-family:monospace;font-size:11px;">${(t._id || '').slice(0, 8)}...</td>
            <td>
                ${t.type === 'ocr' ? '📄 OCR' : (t.type === 'tts' ? '🎤 TTS' : '💬 Чат')}
                ${(t.type === 'tts' && t.status === 'completed' && t.result && t.result.audio_base64) ? 
                    `<br><audio controls src="data:audio/wav;base64,${t.result.audio_base64}" style="height:25px; width:150px; margin-top:5px;"></audio>` : ''}
            </td>
            <td><span class="vm-status-badge ${t.status === 'pending' ? 'partial' : 'online'}">${t.status || '?'}</span></td>
            <td>${formatDate(t.created_at)}</td>
            <td><button class="btn btn-danger btn-sm" onclick="deleteTask('${t._id}')">✕</button></td>
        </tr>
    `).join('');
}

// Новая задача
document.getElementById('btnNewTask')?.addEventListener('click', () => {
    document.getElementById('taskForm').classList.toggle('hidden');
});

document.getElementById('btnCancelTask')?.addEventListener('click', () => {
    document.getElementById('taskForm').classList.add('hidden');
});

document.getElementById('btnSubmitTask')?.addEventListener('click', async () => {
    const type = document.getElementById('taskType').value;
    const payloadText = document.getElementById('taskPayload').value;
    const targetVm = document.getElementById('taskVm').value;

    let payload;
    if (type === 'ocr') payload = { url: payloadText };
    else if (type === 'tts') payload = { text: payloadText };
    else payload = { question: payloadText };

    await apiFetch('/api/tasks', {
        method: 'POST',
        body: JSON.stringify({ type, payload, priority: 5, target_vm: targetVm || null }),
    });

    document.getElementById('taskForm').classList.add('hidden');
    document.getElementById('taskPayload').value = '';
    loadTasks();
});

async function deleteTask(taskId) {
    if (!taskId) return;
    await apiFetch(`/api/tasks/${taskId}`, { method: 'DELETE' });
    loadTasks();
}

// === ЧАТ ===
async function loadConversations() {
    const data = await apiFetch('/api/chat/conversations');
    const chatList = document.getElementById('chatList');

    if (!data || !data.conversations || data.conversations.length === 0) {
        chatList.innerHTML = '<div class="empty-state">Нет переписок</div>';
        return;
    }

    chatList.innerHTML = data.conversations.map(c => `
        <div class="chat-item ${c._id === currentConversationId ? 'active' : ''}" 
             onclick="openConversation('${c._id}')">
            ${c.title || 'Без названия'} 
            <span style="color:var(--text-muted);font-size:11px;">(${c.message_count || 0})</span>
        </div>
    `).join('');
}

async function openConversation(convId) {
    currentConversationId = convId;
    const data = await apiFetch(`/api/chat/conversations/${convId}`);
    const messagesEl = document.getElementById('chatMessages');

    if (!data || !data.messages) {
        messagesEl.innerHTML = '<div class="empty-state">Пустая переписка</div>';
        return;
    }

    messagesEl.innerHTML = data.messages.map(m => `
        <div class="chat-bubble user">${escapeHtml(m.user_message)}</div>
        <div class="chat-bubble ai">${escapeHtml(m.ai_response)}</div>
    `).join('');

    messagesEl.scrollTop = messagesEl.scrollHeight;
    loadConversations(); // Обновить список (выделение)
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text || '';
    return div.innerHTML;
}

document.getElementById('btnNewChat')?.addEventListener('click', () => {
    currentConversationId = null;
    document.getElementById('chatMessages').innerHTML = '<div class="empty-state">Новый чат — введите сообщение</div>';
    document.querySelectorAll('.chat-item').forEach(i => i.classList.remove('active'));
});

document.getElementById('btnSendChat')?.addEventListener('click', sendChatMessage);
document.getElementById('chatInput')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendChatMessage();
    }
});

async function sendChatMessage() {
    const input = document.getElementById('chatInput');
    const message = input.value.trim();
    if (!message) return;

    const model = document.getElementById('chatModel').value;
    const messagesEl = document.getElementById('chatMessages');

    // Показать сообщение пользователя
    if (messagesEl.querySelector('.empty-state')) {
        messagesEl.innerHTML = '';
    }
    messagesEl.innerHTML += `<div class="chat-bubble user">${escapeHtml(message)}</div>`;
    messagesEl.innerHTML += `<div class="chat-bubble ai" id="aiTyping">⏳ Думаю...</div>`;
    messagesEl.scrollTop = messagesEl.scrollHeight;
    input.value = '';

    const data = await apiFetch('/api/chat', {
        method: 'POST',
        body: JSON.stringify({
            message,
            model,
            conversation_id: currentConversationId,
        }),
    });

    const typingEl = document.getElementById('aiTyping');
    if (data && data.response) {
        typingEl.id = '';
        typingEl.textContent = data.response;
        currentConversationId = data.conversation_id;
        loadConversations();
    } else {
        typingEl.id = '';
        typingEl.textContent = '❌ Ошибка запроса';
    }
    messagesEl.scrollTop = messagesEl.scrollHeight;
}

// === ИСТОРИЯ ===
async function loadHistory() {
    const data = await apiFetch('/api/history?limit=50');
    const timeline = document.getElementById('historyTimeline');

    if (!data || !data.events || data.events.length === 0) {
        timeline.innerHTML = '<div class="empty-state">Нет событий</div>';
        return;
    }

    timeline.innerHTML = data.events.map(ev => `
        <div class="event-item">
            <div class="event-icon ${ev.type?.includes('error') ? 'error' : 'info'}">
                ${ev.type?.includes('error') ? '❌' : 'ℹ️'}
            </div>
            <div class="event-text">
                <strong>${ev.type || '?'}</strong><br>
                ${JSON.stringify(ev.details || {}).slice(0, 120)}
            </div>
            <div class="event-time">${formatDate(ev.timestamp)}</div>
        </div>
    `).join('');
}

// === БАЗА ДАННЫХ ===
async function loadCollections() {
    const data = await apiFetch('/api/graph/collections');
    const el = document.getElementById('dbCollections');

    if (!data || !data.collections || data.collections.length === 0) {
        el.innerHTML = '<div class="empty-state">Нет коллекций</div>';
        return;
    }

    el.innerHTML = data.collections.map(c => `
        <div class="db-collection-item" onclick="loadCollectionDocs('${c}', this)">
            🗂️ ${c}
        </div>
    `).join('');
}

async function loadCollectionDocs(name, clickedEl) {
    // Подсветка
    document.querySelectorAll('.db-collection-item').forEach(i => i.classList.remove('active'));
    clickedEl?.classList.add('active');

    const data = await apiFetch(`/api/graph/collection/${name}`);
    const docsEl = document.getElementById('dbDocuments');

    if (!data || !data.documents || data.documents.length === 0) {
        docsEl.innerHTML = '<div class="empty-state">Пустая коллекция</div>';
        return;
    }

    docsEl.innerHTML = `<h3 style="margin-bottom:12px;">📁 ${name} (${data.count} документов)</h3>` +
        data.documents.map(d => `
            <div class="db-doc-item">${JSON.stringify(d, null, 2)}</div>
        `).join('');
}

// === УПРАВЛЕНИЕ МОДЕЛЯМИ ===
async function loadModels() {
    const models = await apiFetch('/api/models');
    const grid = document.getElementById('installedModelsGrid');
    const chatSelect = document.getElementById('chatModel');
    
    if (!models || models.length === 0) {
        grid.innerHTML = '<div class="empty-state">Нет установленных моделей</div>';
        return;
    }

    // Обновляем сетку
    grid.innerHTML = models.map(m => `
        <div class="model-card">
            <div class="model-header">
                <span class="model-name">${m.name}</span>
                <span class="model-meta">${m.parameter_size || ''}</span>
            </div>
            <div class="model-stats">
              <span>💾 ${(m.size / (1024*1024*1024)).toFixed(2)} GB</span>
              <span>🕒 ${new Date(m.modified_at).toLocaleDateString()}</span>
            </div>
            <div class="model-actions">
                <button class="btn btn-danger btn-sm" onclick="showDeleteModal('${m.name}')">Удалить</button>
            </div>
        </div>
    `).join('');

    // Обновляем список в чате (сохраняя Gemini и Claude optgroup)
    const staticGroups = Array.from(chatSelect.children).filter(el => el.tagName === 'OPTGROUP');
    chatSelect.innerHTML = '';
    staticGroups.forEach(g => chatSelect.appendChild(g));

    if (models.length > 0) {
        const ollamaGroup = document.createElement('optgroup');
        ollamaGroup.label = '🖥 Ollama (локальные)';
        models.forEach(m => {
            const opt = document.createElement('option');
            opt.value = m.name;
            opt.textContent = `🤖 ${m.name}`;
            ollamaGroup.appendChild(opt);
        });
        chatSelect.appendChild(ollamaGroup);
    }
}

// Поиск и установка
document.getElementById('btnSearchModels')?.addEventListener('click', async () => {
    const q = document.getElementById('modelSearchInput').value.trim();
    if (!q) return;
    
    const data = await apiFetch(`/api/models/search?q=${q}`);
    const resultsCard = document.getElementById('searchResultCard');
    const resultsList = document.getElementById('searchResultsList');
    
    if (data && data.results) {
        resultsCard.style.display = 'block';
        resultsList.innerHTML = data.results.map(r => `
            <div class="search-result-item">
                <span>${r}</span>
                <button class="btn btn-primary btn-sm" onclick="pullModel('${r}')">Скачать</button>
            </div>
        `).join('');
    }
});

async function pullModel(name) {
    if (!name) return;
    const btn = event.target;
    const originalText = btn.textContent;
    btn.disabled = true;
    btn.textContent = '⏳...';

    const res = await apiFetch('/api/models/pull', {
        method: 'POST',
        body: JSON.stringify({ name })
    });

    if (res && res.status === 'started') {
        alert(`Загрузка ${name} начата в фоне. Обновите список через минуту.`);
        btn.textContent = 'Начато';
    } else {
        alert('Ошибка при запуске загрузки');
        btn.disabled = false;
        btn.textContent = originalText;
    }
}

// Удаление с подтверждением
let modelToDelete = null;

function showDeleteModal(name) {
    modelToDelete = name;
    document.getElementById('deleteModelName').textContent = name;
    document.getElementById('deleteConfirmInput').value = '';
    document.getElementById('btnConfirmDelete').disabled = true;
    document.getElementById('deleteModal').classList.remove('hidden');
}

document.getElementById('deleteConfirmInput')?.addEventListener('input', (e) => {
    document.getElementById('btnConfirmDelete').disabled = (e.target.value !== 'удалить');
});

document.getElementById('btnCancelDelete')?.addEventListener('click', () => {
    document.getElementById('deleteModal').classList.add('hidden');
    modelToDelete = null;
});

document.getElementById('btnConfirmDelete')?.addEventListener('click', async () => {
    if (!modelToDelete) return;
    
    const res = await apiFetch(`/api/models/${modelToDelete}?confirmation=удалить`, {
        method: 'DELETE'
    });

    if (res && res.status === 'deleted') {
        document.getElementById('deleteModal').classList.add('hidden');
        loadModels();
    } else {
        alert('Ошибка при удалении');
    }
});

// === ЧАСЫ ===
function updateClock() {
    const now = new Date();
    document.getElementById('clock').textContent = now.toLocaleTimeString('ru-RU');
}
setInterval(updateClock, 1000);
updateClock();

// === МОБИЛЬНОЕ МЕНЮ ===
document.getElementById('menuToggle')?.addEventListener('click', () => {
    document.getElementById('sidebar').classList.toggle('open');
});

// === АВТООБНОВЛЕНИЕ ===
setInterval(() => {
    loadPageData(currentPage);
}, CONFIG.refreshInterval);

// === НАЧАЛЬНАЯ ЗАГРУЗКА ===
initSplash();
loadOverview();
loadModels(); // Подгрузить модели для селекта чата сразу
