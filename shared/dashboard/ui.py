"""Static HTML and strict-DOM JS UI for PA²S local dashboard."""

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>PA²S Local Operator Dashboard</title>
  <style>
    :root {
      --bg: #0f1419;
      --panel: #171e26;
      --border: #2a3441;
      --text: #e6edf3;
      --muted: #8b949e;
      --accent: #3fb950;
      --warn: #d29922;
      --danger: #f85149;
      --link: #58a6ff;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 20px;
      font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    h1, h2, h3 { margin: 0 0 10px 0; font-weight: 600; }
    .banner {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 16px;
      margin-bottom: 16px;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
      gap: 16px;
    }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 16px;
      margin-bottom: 16px;
    }
    .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    label { display: block; font-size: 12px; color: var(--muted); margin-top: 8px; }
    input, textarea, select {
      width: 100%;
      padding: 8px;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: #0d1117;
      color: var(--text);
      font-family: inherit;
    }
    button {
      margin-top: 10px;
      padding: 7px 14px;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: #238636;
      color: #ffffff;
      cursor: pointer;
      font-weight: 600;
    }
    button.secondary { background: #21262d; }
    button.warn { background: #9e6a03; }
    .entry {
      border-top: 1px solid var(--border);
      padding: 10px 0;
    }
    .badge {
      display: inline-block;
      padding: 2px 7px;
      border-radius: 4px;
      font-size: 12px;
      background: #21262d;
      margin-right: 6px;
    }
    .badge.veto { background: #6e1c1c; }
    .badge.hold { background: #5c4206; }
    .badge.claim { background: #1c4a3a; }
    .badge.park { background: #1f4b8e; }
    .muted { color: var(--muted); font-size: 13px; }
    .error { color: var(--danger); font-size: 13px; margin-top: 8px; }
    .hidden { display: none; }
    pre {
      white-space: pre-wrap;
      word-break: break-word;
      background: #0d1117;
      padding: 8px;
      border-radius: 6px;
      border: 1px solid var(--border);
      font-size: 12px;
    }
  </style>
</head>
<body>
  <header class="banner">
    <div class="row" style="justify-content: space-between;">
      <div>
        <h1>PA²S Local Operator Dashboard</h1>
        <div id="coverage-note" class="muted"></div>
        <div id="trust-note" class="muted"></div>
      </div>
      <div id="auth-controls" class="row hidden">
        <button id="refresh-btn" class="secondary" type="button">Refresh</button>
        <button id="logout-btn" class="secondary" type="button">Logout</button>
      </div>
    </div>
  </header>

  <section id="login-panel" class="card">
    <h2>Unlock Dashboard</h2>
    <p class="muted">Enter the one-time in-memory token printed in the terminal when the server started.</p>
    <form id="login-form">
      <label for="token-input">Ephemeral Token</label>
      <input id="token-input" type="password" autocomplete="off" required>
      <button type="submit">Authenticate</button>
      <div id="login-error" class="error"></div>
    </form>
  </section>

  <main id="app-panel" class="hidden">
    <div id="global-error" class="error"></div>
    <div id="overview-error" class="error"></div>
    <div class="grid">
      <section class="card">
        <h2>Projects &amp; Recall Hand-offs</h2>
        <div id="recall-list"></div>
      </section>

      <section class="card">
        <h2>Shared Coordination Board</h2>
        <form id="board-post-form">
          <label for="board-project">Project Root</label>
          <input id="board-project" required placeholder="/abs/path/to/repo">
          <div class="row">
            <div style="flex:1">
              <label for="board-kind">Kind</label>
              <select id="board-kind">
                <option value="message">message</option>
                <option value="claim">claim</option>
                <option value="release">release</option>
                <option value="handoff">handoff</option>
                <option value="hold">hold</option>
                <option value="veto">veto</option>
                <option value="question">question</option>
              </select>
            </div>
            <div style="flex:1">
              <label for="board-scope">Scope Key</label>
              <input id="board-scope" placeholder="required for claim/hold/veto">
            </div>
          </div>
          <label for="board-body">Body</label>
          <textarea id="board-body" rows="2" required></textarea>
          <button type="submit">Post to Board</button>
        </form>
        <div id="board-feed" style="margin-top: 12px;"></div>
      </section>
    </div>

    <div class="grid">
      <section class="card">
        <h2>Supervision Parks &amp; Roots</h2>
        <div id="project-errors-list"></div>
        <div id="supervision-list"></div>
      </section>

      <section class="card">
        <h2>Cross-Runtime Supervision Launcher (Live Sessions Only)</h2>
        <p class="muted">Previews authority text and attaches over existing live Claude Code and Codex root sessions; never spawns clients.</p>
        <form id="launch-form">
          <label for="launch-state-dir">Supervision State Dir</label>
          <input id="launch-state-dir" required>
          <label for="launch-binding-id">Binding ID (optional; defaults per supervisor)</label>
          <input id="launch-binding-id" placeholder="dashboard-sup-...">
          <div class="row">
            <div style="flex:1">
              <label for="launch-sup-rt">Supervisor Runtime</label>
              <select id="launch-sup-rt"><option value="claude">claude</option><option value="codex">codex</option></select>
            </div>
            <div style="flex:2">
              <label for="launch-sup-sid">Supervisor Session UUID</label>
              <input id="launch-sup-sid" required>
            </div>
          </div>
          <div class="row">
            <div style="flex:1">
              <label for="launch-tgt-rt">Target Runtime</label>
              <select id="launch-tgt-rt"><option value="codex">codex</option><option value="claude">claude</option></select>
            </div>
            <div style="flex:2">
              <label for="launch-tgt-sid">Target Session UUID</label>
              <input id="launch-tgt-sid" required>
            </div>
          </div>
          <label for="launch-task-id">Task ID</label>
          <input id="launch-task-id" required placeholder="xr-task-1">
          <label for="launch-mandate">Operator Mandate (recorded in registry)</label>
          <textarea id="launch-mandate" rows="2" required></textarea>
          <label for="launch-tokens">Token Ceiling</label>
          <input id="launch-tokens" type="number" value="50000" min="1" required>
          <div class="row">
            <button id="preview-btn" class="secondary" type="button">Preview Authority</button>
            <button type="submit">Attach &amp; Launch Task</button>
          </div>
          <div id="launch-result" class="muted"></div>
          <pre id="launch-authority" class="hidden"></pre>
        </form>
      </section>
    </div>
  </main>

  <script src="/app.js" defer></script>
</body>
</html>
"""

APP_JS = """(function () {
  'use strict';

  var csrfToken = null;
  var session = 0;
  var refreshTimer = null;
  var refreshing = false;
  var refreshQueued = false;
  var replies = new Map();
  var pendingFocus = null;

  document.addEventListener('focusin', function () {
    pendingFocus = null;
  });

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function showGlobalError(msg) {
    document.getElementById('global-error').textContent = msg ? String(msg) : '';
  }

  async function api(path, options) {
    var started = session;
    var opts = Object.assign({ credentials: 'same-origin', headers: {} }, options || {});
    if (opts.method === 'POST') {
      opts.headers['Content-Type'] = 'application/json';
      if (csrfToken) opts.headers['X-PA2S-CSRF'] = csrfToken;
    }
    var resp = await fetch(path, opts);
    if (resp.status === 401 && csrfToken && started === session) endSession();
    var data = await resp.json();
    if (!resp.ok || !data.ok) {
      var err = new Error(data.error || ('HTTP ' + resp.status));
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  function showAuthenticated(yes) {
    document.getElementById('login-panel').classList.toggle('hidden', yes);
    document.getElementById('app-panel').classList.toggle('hidden', !yes);
    document.getElementById('auth-controls').classList.toggle('hidden', !yes);
  }

  function endSession() {
    session++;
    csrfToken = null;
    clearTimeout(refreshTimer);
    refreshQueued = false;
    replies.clear();
    pendingFocus = null;
    showAuthenticated(false);
    showGlobalError('');
    document.getElementById('overview-error').textContent = '';
    ['board-feed', 'supervision-list', 'recall-list', 'project-errors-list'].forEach(function (id) {
      clear(document.getElementById(id));
    });
  }

  function renderRecall(recall) {
    var container = document.getElementById('recall-list');
    clear(container);
    if (recall.error) {
      container.appendChild(el('div', 'err', 'Recall unavailable: ' + recall.error));
      return;
    }
    if (!recall.projects.length) {
      container.appendChild(el('p', 'muted', 'No recall project stores discovered.'));
      return;
    }
    recall.projects.forEach(function (proj) {
      var box = el('div', 'entry');
      box.appendChild(el('h3', '', proj.project_root));
      if (proj.error) {
        box.appendChild(el('div', 'err', 'Project store unavailable: ' + proj.error));
        container.appendChild(box);
        return;
      }
      box.appendChild(el('div', 'muted', 'Sessions: ' + proj.session_count));
      (proj.sessions || []).slice(0, 10).forEach(function (sess) {
        var row = el('div', 'entry');
        row.appendChild(el('span', 'badge', sess.client + ':' + sess.session_id));
        if (sess.name) row.appendChild(el('span', 'badge', sess.name));
        if (sess.latest_handoff && sess.latest_handoff.text) {
          row.appendChild(el('pre', '', sess.latest_handoff.text));
        }
        box.appendChild(row);
      });
      container.appendChild(box);
    });
  }

  function renderBoard(board, replyInput) {
    var container = document.getElementById('board-feed');
    clear(container);
    if (board.error) {
      container.appendChild(el('div', 'err', 'Board unavailable: ' + board.error));
      return;
    }
    if (!board.exists) {
      container.appendChild(el('p', 'muted', 'Board database not initialized yet.'));
      return;
    }
    (board.active_claims || []).forEach(function (claim) {
      var row = el('div', 'entry');
      row.appendChild(el('span', 'badge claim', 'CLAIM ' + claim.id));
      row.appendChild(el('span', '', '[' + (claim.scope_key || 'scope') + '] ' + claim.body));
      container.appendChild(row);
    });
    (board.active_vetoes || []).concat(board.active_holds || []).forEach(function (item) {
      var row = el('div', 'entry');
      row.appendChild(el('span', 'badge ' + item.kind, item.kind.toUpperCase() + ' ' + item.id));
      row.appendChild(el('span', '', (item.scope_key ? '[' + item.scope_key + '] ' : '') + item.body));
      var btn = el('button', 'warn', 'Lift');
      btn.type = 'button';
      btn.addEventListener('click', async function () {
        showGlobalError('');
        var started = session;
        try {
          await api('/api/board/lift', { method: 'POST', body: JSON.stringify({ ref_id: item.id, reason: 'Lifted via PA2S dashboard' }) });
          if (started !== session) return;
          await refreshOverview();
        } catch (err) {
          if (started !== session) return;
          showGlobalError(err.message);
        }
      });
      row.appendChild(btn);
      container.appendChild(row);
    });
    (board.open_questions || []).forEach(function (q) {
      var row = el('div', 'entry');
      row.appendChild(el('span', 'badge', 'QUESTION ' + q.id));
      row.appendChild(el('span', '', q.body));
      var input = replyInput(['question', q.id]);
      input.placeholder = 'Board reply...';
      var btn = el('button', 'secondary', 'Reply Question');
      btn.type = 'button';
      btn.addEventListener('click', async function () {
        if (!input.value.trim()) return;
        showGlobalError('');
        var started = session;
        try {
          await api('/api/board/reply', { method: 'POST', body: JSON.stringify({ ref_id: q.id, body: input.value.trim() }) });
          if (started !== session) return;
          await refreshOverview();
        } catch (err) {
          if (started !== session) return;
          showGlobalError(err.message);
        }
      });
      row.appendChild(input);
      row.appendChild(btn);
      container.appendChild(row);
    });
    (board.recent_entries || []).slice(0, 15).forEach(function (entry) {
      var row = el('div', 'entry');
      row.appendChild(el('span', 'badge', entry.kind));
      row.appendChild(el('span', 'muted', entry.runtime + ' (' + entry.project_root + '): '));
      row.appendChild(el('span', '', entry.body));
      container.appendChild(row);
    });
  }

  function renderProjectErrors(errors) {
    var container = document.getElementById('project-errors-list');
    clear(container);
    if (!errors || !errors.length) return;
    var box = el('div', 'entry');
    box.appendChild(el('h3', '', 'Project Lookup Errors'));
    errors.forEach(function (entry) {
      var row = el('div', 'entry');
      row.appendChild(el('span', 'badge', 'PROJECT ERROR'));
      row.appendChild(el('span', '', (entry.state_dir || '') + ' / task ' + (entry.task_id || '') + ': ' + entry.error));
      box.appendChild(row);
    });
    container.appendChild(box);
  }

  function renderSupervision(sup, replyInput) {
    var container = document.getElementById('supervision-list');
    clear(container);
    if (sup.error) {
      container.appendChild(el('div', 'err', 'Supervision unavailable: ' + sup.error));
      return;
    }
    if (!sup.roots.length) {
      container.appendChild(el('p', 'muted', 'No supervision state roots discovered.'));
      return;
    }
    sup.roots.forEach(function (root) {
      var box = el('div', 'entry');
      box.appendChild(el('h3', '', root.state_dir + (root.schema_version !== undefined ? ' (schema v' + root.schema_version + ')' : '')));
      if (root.error) {
        box.appendChild(el('div', 'err', 'Root unavailable: ' + root.error));
        container.appendChild(box);
        return;
      }
      (root.tasks || []).forEach(function (t) {
        var trow = el('div', 'entry');
        trow.appendChild(el('span', 'badge', t.status));
        trow.appendChild(el('span', 'badge', (t.runtimes || []).join(' <-> ')));
        trow.appendChild(el('span', '', t.id + ' — ' + (t.instruction || '')));
        if (t.spend) {
          var spendKnown = (t.spend.value !== null && t.spend.value !== undefined);
          var spendText = spendKnown
            ? ('Spend: ' + String(t.spend.value) + ' / ' + String(t.spend.ceiling) + ' ' + String(t.spend.unit))
            : ('Spend: unknown (lower bound >= ' + String(t.spend.lower_bound) + ') / ' + String(t.spend.ceiling) + ' ' + String(t.spend.unit) + ((t.spend.unknown && t.spend.unknown.length) ? ' [' + t.spend.unknown.join(', ') + ']' : ''));
          trow.appendChild(el('div', 'muted', spendText));
        }
        box.appendChild(trow);
      });
      (root.open_parks || []).forEach(function (park) {
        var prow = el('div', 'entry');
        prow.appendChild(el('span', 'badge park', 'PARK ' + park.id));
        prow.appendChild(el('span', 'badge', park.status));
        prow.appendChild(el('span', '', 'Task ' + park.task_id + ' (' + park.reason + ')'));
        var req = park.request || {};
        if (req.completed) {
          prow.appendChild(el('div', 'muted', 'State: ' + req.completed));
        }
        if (req.item) {
          prow.appendChild(el('div', 'muted', 'Ask-first item: ' + req.item));
        }
        if ((req.cites || []).length) {
          prow.appendChild(el('div', 'muted', 'Cites: ' + req.cites.join(', ')));
        }
        (req.questions || []).forEach(function (q, qidx) {
          var qbox = el('div', 'entry');
          qbox.appendChild(el('div', '', 'Q' + (qidx + 1) + ': ' + (q.matter || '')));
          var opts = q.options || [];
          if (opts.length) {
            var ol = el('ol', 'muted');
            opts.forEach(function (opt) {
              ol.appendChild(el('li', '', opt));
            });
            qbox.appendChild(ol);
          }
          if (q.recommendation) {
            qbox.appendChild(el('div', 'muted', 'Recommendation: ' + q.recommendation));
          }
          prow.appendChild(qbox);
        });
        if ((park.positions || []).length) {
          prow.appendChild(el('pre', '', 'Challenge positions: ' + JSON.stringify(park.positions, null, 2)));
        }
        if (park.status === 'parked') {
          var pinput = replyInput(['park', root.state_dir, park.task_id, park.id]);
          pinput.placeholder = 'Reply to reactivate supervision task...';
          var pbtn = el('button', '', 'Reply & Resume Task');
          pbtn.type = 'button';
          pbtn.addEventListener('click', async function () {
            if (!pinput.value.trim()) return;
            showGlobalError('');
            var started = session;
            try {
              await api('/api/supervision/park-reply', {
                method: 'POST',
                body: JSON.stringify({ state_dir: park.state_dir, task_id: park.task_id, park_id: park.id, body: pinput.value.trim() }),
              });
              if (started !== session) return;
              await refreshOverview();
            } catch (err) {
              if (started !== session) return;
              showGlobalError(err.message);
            }
          });
          prow.appendChild(pinput);
          prow.appendChild(pbtn);
        } else {
          prow.appendChild(el('div', 'muted', 'Challenge review in progress — reply unlocks once parked.'));
        }
        box.appendChild(prow);
      });
      container.appendChild(box);
    });
  }

  function renderOverview(ov) {
    var active = pendingFocus || document.activeElement;
    pendingFocus = null;
    var nextReplies = new Map();
    function replyInput(identity) {
      var key = JSON.stringify(identity);
      var input = replies.get(key) || el('input', '');
      nextReplies.set(key, input);
      return input;
    }
    document.getElementById('coverage-note').textContent = ov.client_coverage.note;
    document.getElementById('trust-note').textContent = ov.trust_boundary;
    renderRecall(ov.recall);
    renderBoard(ov.board, replyInput);
    renderProjectErrors(ov.project_errors);
    renderSupervision(ov.supervision, replyInput);
    nextReplies.forEach(function (input) {
      if (input === active) {
        var start = input.selectionStart, end = input.selectionEnd, direction = input.selectionDirection;
        input.focus({ preventScroll: true });
        input.setSelectionRange(start, end, direction);
      }
    });
    var failedRoots = new Set((ov.supervision.roots || []).filter(function (root) {
      return root.error;
    }).map(function (root) { return root.state_dir; }));
    replies.forEach(function (input, key) {
      if (nextReplies.has(key)) return;
      var identity = JSON.parse(key);
      var unavailable = identity[0] === 'question' ? ov.board.error
        : ov.supervision.error || failedRoots.has(identity[1]);
      if (unavailable) {
        nextReplies.set(key, input);
        if (input === active) pendingFocus = input;
      }
    });
    replies = nextReplies;
  }

  async function refreshOverview() {
    if (!csrfToken) return;
    if (refreshing) {
      refreshQueued = true;
      return;
    }
    clearTimeout(refreshTimer);
    refreshing = true;
    var started = session;
    var error = document.getElementById('overview-error');
    try {
      var data = await api('/api/overview');
      if (started !== session) return;
      renderOverview(data.result);
      error.textContent = '';
    } catch (err) {
      if (started === session) error.textContent = err.message;
    } finally {
      refreshing = false;
      if (refreshQueued) {
        refreshQueued = false;
        refreshOverview();
      } else if (csrfToken) {
        refreshTimer = setTimeout(refreshOverview, 5000);
      }
    }
  }

  function buildLaunchPayload(dryRun) {
    var supRt = document.getElementById('launch-sup-rt').value;
    var supSid = document.getElementById('launch-sup-sid').value.trim();
    var tgtRt = document.getElementById('launch-tgt-rt').value;
    var tgtSid = document.getElementById('launch-tgt-sid').value.trim();
    var mandate = document.getElementById('launch-mandate').value.trim();
    var ceiling = Number(document.getElementById('launch-tokens').value);
    var taskId = document.getElementById('launch-task-id').value.trim();
    var bindingInput = document.getElementById('launch-binding-id').value.trim();
    var bindingId = bindingInput || ('dashboard-' + supSid.slice(0, 8));
    return {
      state_dir: document.getElementById('launch-state-dir').value.trim(),
      dry_run: Boolean(dryRun),
      mandate_text: mandate,
      binding: {
        id: bindingId,
        supervisor: { runtime: supRt, session_id: supSid },
        targets: [{ runtime: tgtRt, session_id: tgtSid }],
      },
      task: {
        id: taskId,
        mode: 'completion',
        target_ids: [tgtSid],
        instruction: mandate,
        scope: 'Attached via dashboard over existing live root sessions.',
        acceptance: [{ text: mandate, owner: tgtSid }],
        limits: { spend: { unit: 'tokens', target: Math.max(1, Math.floor(ceiling * 0.8)), ceiling: ceiling } },
      },
    };
  }

  document.getElementById('login-form').addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var errEl = document.getElementById('login-error');
    errEl.textContent = '';
    var tok = document.getElementById('token-input').value.trim();
    var attempt = ++session;
    try {
      var data = await api('/login', { method: 'POST', body: JSON.stringify({ token: tok }) });
      if (attempt !== session) return;
      csrfToken = data.csrf_token;
      document.getElementById('token-input').value = '';
      showAuthenticated(true);
      await refreshOverview();
    } catch (err) {
      if (attempt === session) errEl.textContent = err.message;
    }
  });

  document.getElementById('logout-btn').addEventListener('click', async function () {
    var logout = api('/logout', { method: 'POST', body: '{}' });
    endSession();
    var ended = session;
    try {
      await logout;
    } catch (err) {
      if (ended === session) document.getElementById('login-error').textContent = err.message;
    }
  });

  document.getElementById('refresh-btn').addEventListener('click', function () {
    refreshOverview();
  });

  document.getElementById('board-post-form').addEventListener('submit', async function (ev) {
    ev.preventDefault();
    showGlobalError('');
    var started = session;
    try {
      await api('/api/board/post', {
        method: 'POST',
        body: JSON.stringify({
          project_root: document.getElementById('board-project').value.trim(),
          kind: document.getElementById('board-kind').value,
          scope_key: document.getElementById('board-scope').value.trim() || null,
          body: document.getElementById('board-body').value.trim(),
        }),
      });
      if (started !== session) return;
      document.getElementById('board-body').value = '';
      await refreshOverview();
    } catch (err) {
      if (started !== session) return;
      showGlobalError(err.message);
    }
  });

  document.getElementById('preview-btn').addEventListener('click', async function () {
    var outEl = document.getElementById('launch-result');
    var authEl = document.getElementById('launch-authority');
    outEl.textContent = '';
    authEl.classList.add('hidden');
    var started = session;
    try {
      var res = await api('/api/supervision/launch', { method: 'POST', body: JSON.stringify(buildLaunchPayload(true)) });
      if (started !== session) return;
      outEl.textContent = 'Dry-run authority preview ready.';
      authEl.textContent = res.result.authority || '';
      authEl.classList.remove('hidden');
    } catch (err) {
      if (started !== session) return;
      outEl.textContent = 'Preview error: ' + err.message;
    }
  });

  document.getElementById('launch-form').addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var outEl = document.getElementById('launch-result');
    var authEl = document.getElementById('launch-authority');
    outEl.textContent = '';
    var started = session;
    try {
      var res = await api('/api/supervision/launch', { method: 'POST', body: JSON.stringify(buildLaunchPayload(false)) });
      if (started !== session) return;
      outEl.textContent = 'Launched task ' + res.result.task.id + ' (' + res.result.mandate.ref + ').';
      if (res.result.ledger_problems) outEl.textContent += ' ' + res.result.ledger_problems.join(' ');
      if (res.result.authority_error) outEl.textContent += ' Authority unavailable: ' + res.result.authority_error;
      authEl.textContent = res.result.authority || '';
      authEl.classList.remove('hidden');
      await refreshOverview();
    } catch (err) {
      if (started !== session) return;
      outEl.textContent = 'Error: ' + err.message;
    }
  });

  api('/api/session').then(function (data) {
    if (session !== 0) return;
    if (data.authenticated && data.csrf_token) {
      csrfToken = data.csrf_token;
      showAuthenticated(true);
      refreshOverview();
    } else {
      showAuthenticated(false);
    }
  }).catch(function (err) {
    if (session !== 0) return;
    showAuthenticated(false);
    document.getElementById('login-error').textContent = err.message;
  });
})();
"""
