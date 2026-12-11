const isLocalFile = window.location.protocol === 'file:';
const apiBasePath = new URL('./', window.location.href).pathname;
const storageKey = 'pause-demo-thread-id';

const elements = {
  taskInput: document.getElementById('task-input'),
  composerPause: document.getElementById('composer-pause'),
  toolbarPause: document.getElementById('toolbar-pause'),
  start: document.getElementById('start'),
  resume: document.getElementById('resume'),
  badge: document.getElementById('badge'),
  completedSteps: document.getElementById('completed-steps'),
  totalSteps: document.getElementById('total-steps'),
  progress: document.getElementById('progress'),
  progressFill: document.getElementById('progress-fill'),
  statusNote: document.getElementById('status-note'),
  threadId: document.getElementById('thread-id'),
  events: document.getElementById('events'),
  error: document.getElementById('error'),
  fileNotice: document.getElementById('file-notice'),
};

const statusLabels = {
  idle: '未开始',
  running: '执行中',
  pause_requested: '请求暂停',
  paused: '已暂停',
  completed: '已完成',
};

const statusNotes = {
  idle: '启动任务后，进度会在这里更新。',
  running: '任务正在执行。点击任一暂停按钮可请求在步骤结束后停下。',
  pause_requested: '暂停请求已收到。当前步骤结束后将保存进度并暂停。',
  paused: '任务已暂停。点击「继续任务」会从下一步开始。',
  completed: '所有模拟步骤已完成。可以开始一个新任务。',
};

let currentId = isLocalFile ? null : localStorage.getItem(storageKey);
let currentStatus = 'idle';
let polling = false;

async function request(path, options = {}) {
  const response = await fetch(apiBasePath + path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const data = await response.json();

  if (!response.ok) {
    const message = typeof data.detail === 'string'
      ? data.detail
      : `请求失败（${response.status}）`;
    throw new Error(message);
  }

  return data;
}

function renderEvents(messages) {
  const items = messages.map((message) => {
    const item = document.createElement('li');
    item.textContent = message;
    return item;
  });

  elements.events.replaceChildren(...items);
}

function render(job) {
  currentId = job.thread_id;
  currentStatus = job.status;
  localStorage.setItem(storageKey, currentId);

  elements.badge.textContent = statusLabels[job.status];
  elements.badge.dataset.status = job.status;
  elements.completedSteps.textContent = job.completed_steps;
  elements.totalSteps.textContent = `/ ${job.total_steps}`;
  elements.progressFill.style.width = `${job.completed_steps / job.total_steps * 100}%`;
  elements.progress.setAttribute('aria-valuemax', String(job.total_steps));
  elements.progress.setAttribute('aria-valuenow', String(job.completed_steps));
  elements.statusNote.textContent = statusNotes[job.status];
  elements.threadId.textContent = job.thread_id;

  const canPause = job.status === 'running';
  const canResume = job.status === 'paused' || job.status === 'pause_requested';
  elements.composerPause.disabled = !canPause;
  elements.toolbarPause.disabled = !canPause;
  elements.resume.disabled = !canResume;
  elements.start.disabled = job.status !== 'completed';
  elements.taskInput.readOnly = job.status !== 'completed';

  renderEvents(job.events);
}

async function refresh() {
  if (!currentId || polling) return;

  polling = true;
  try {
    render(await request(`status/${currentId}`));
  } catch (error) {
    elements.error.textContent = error.message;
  } finally {
    polling = false;
  }
}

async function runAction(path, body) {
  elements.error.textContent = '';

  try {
    const job = await request(path, {
      method: 'POST',
      body: body ? JSON.stringify(body) : undefined,
    });
    render(job);
  } catch (error) {
    elements.error.textContent = error.message;
  }
}

elements.start.addEventListener('click', () => {
  const task = elements.taskInput.value.trim();
  if (!task) {
    elements.error.textContent = '请先输入任务内容。';
    return;
  }

  runAction('start', { task, total_steps: 8 });
});

function pause() {
  if (currentId) runAction(`pause/${currentId}`);
}

elements.composerPause.addEventListener('click', pause);
elements.toolbarPause.addEventListener('click', pause);
elements.resume.addEventListener('click', () => {
  if (currentId) runAction(`resume/${currentId}`);
});

if (isLocalFile) {
  elements.fileNotice.hidden = false;
  elements.start.disabled = true;
  elements.taskInput.readOnly = true;
}

if (currentId) refresh();

setInterval(() => {
  if (currentId && ['running', 'pause_requested'].includes(currentStatus)) {
    refresh();
  }
}, 450);
