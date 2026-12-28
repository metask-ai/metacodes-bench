'use strict';
const icons = {
  play: 'M6 4v16l13-8Z',
  right: 'm9 5 7 7-7 7',
  x: 'M5 5l14 14M19 5 5 19',
  reset: 'M4 4v6h6M4 10a8 8 0 1 1 1 7',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  back: 'M20 12H4m6 6-6-6 6-6',
  theme:
    'M12 2v2m0 16v2M2 12h2m16 0h2M4.9 4.9l1.5 1.5m11.2 11.2 1.5 1.5M4.9 19.1l1.5-1.5M17.6 6.4l1.5-1.5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
  moon: 'M20.7 14A9 9 0 0 1 10 3.3 9 9 0 1 0 20.7 14Z',
  model: 'M12 2 3 7v10l9 5 9-5V7ZM3 7l9 5 9-5m-9 5v10',
  env: 'M4 4h16v6H4zM4 14h16v6H4zM7 7h1M7 17h1',
  harness: 'M3 3h6v6H3zM15 15h6v6h-6zM6 9v6a3 3 0 0 0 3 3h6M15 6h5m-2.5-2.5v5',
  pass: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6',
  review: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5m0 4h.01',
  wait: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
  scope: 'M3 4h18v16H3zM8 4v16M3 10h18M3 15h18',
  duel: 'M3 7h17m-4-4 4 4-4 4M21 17H4m4-4-4 4 4 4',
  grade: 'M4 6h16M4 12h11M4 18h6',
  steps: 'M4 4h16v16H4zM12 4v16M7 8h2m6 0h2M7 12h2m6 0h2',
  graph: 'M4 18V9m5 9V4m6 14v-7m5 7V7',
  waves: 'M2 12h4l3-8 5 16 3-8h5',
};
const agents = ['claude-code', 'codex', 'pi', 'metacodes'];
const names = ['Claude Code', 'Codex', 'Pi', 'MetaCodes'];
const harnesses = [
  ['claude', 'Claude Code'],
  ['codex', 'Codex'],
];
const categories = {
  pass: '通过',
  env: '环境',
  model: '模型',
  harness: 'Harness',
  review: '待复核',
  wait: '待分析',
  running: '运行中',
};
const gaps = {
  loss: '仅对照通过',
  gain: '仅目标通过',
  both: '共同通过',
  failed: '共同失败',
  excluded: '环境影响',
  missing: '缺测 / 无效',
};
const priorities = {
  P0: 'MetaCodes 未稳定通过，其他至少两个稳定通过',
  P1: 'MetaCodes 未稳定通过，其他只有一个稳定通过',
  P2: 'MetaCodes 未稳定通过，其他都没有稳定通过',
  P3: 'MetaCodes 稳定通过',
};
const groups = {
  others_pass: ['调优队列', 'harness', 'MetaCodes 没有通过，至少一个对照 Agent 通过过'],
  none_pass: ['谁都没过', 'review', '四个 Agent 都没有通过，先查题目和判分'],
  flaky: ['不稳定', 'env', 'MetaCodes 通过过，但不是每次都过'],
  stable: ['稳定通过', 'pass', 'MetaCodes 每次有效尝试都通过'],
};
const findingSources = {
  autofa: 'AutoFA 归因',
  claude: 'Claude Code 修订',
  rule: '规则识别',
  missing: '缺少可分析的步骤',
};
const runEnds = {
  max_turns: '达到轮数上限，被截断',
  timeout: '达到用时上限，被截断',
  output_tokens: '达到输出 Token 上限，被截断',
  context_length: '超出上下文窗口，被截断',
  budget: '用完成本预算，被截断',
  unexecuted_tool_call: '未被截断，最后一次工具调用混进思考内容、没有执行',
  empty_reply: '未被截断，模型返回空回复后结束',
  completed: '未被截断，Agent 自行结束',
  unrecorded: '未记录截断',
  other: '异常或其他原因停止',
};
const levels = {
  all: ['稳定通过', 'pass'],
  some: ['部分通过', 'env'],
  none: ['全部未通过', 'harness'],
};
const metacodes = agents.indexOf('metacodes');
const peerAgents = [0, 1, 2, 3].filter((a) => a !== metacodes);
const gradeColumns = [metacodes, ...peerAgents];
const app = document.getElementById('app'),
  modal = document.querySelector('dialog');
let board,
  traces = [],
  rows = [],
  patterns = [],
  scope = emptyScope(),
  view = 0,
  axis = 'tasks',
  sort = 'default',
  target = 3,
  baseline = 0;
let selected,
  other,
  criteria = {},
  loading = 0,
  timer,
  poll,
  feedOpen,
  continued;
const fmt = (n) => String(n).padStart(2, '0');
const pct = (n, total) => (total ? Math.round((n * 100) / total) + '%' : '—');
const cat = (r) => board.taxonomy[r.code]?.category || r.code;
const label = (r) => board.taxonomy[r.code]?.name_zh || categories[cat(r)];
const count = (k, items = traces) => items.filter((r) => cat(r) === k).length;
const keys = () => Object.keys(categories).filter((k) => count(k));
const title = (r) => r.task + ' · 第 ' + r.attempt + ' 次';
const traceUrl = (r) => '/#/job/' + encodeURIComponent(r.job) + '/' + encodeURIComponent(r.trial);
function h(tag, cls, ...children) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  el.append(...children.flat().filter((c) => c != null && c !== false));
  return el;
}
const div = (cls, ...children) => h('div', cls, ...children);
const small = (text) => h('small', '', text);
const bold = (text) => h('b', '', text);
const color = (el, k) => {
  el.style.setProperty('--color', 'var(--' + k + ')');
  return el;
};
const dot = (k) => color(h('i', 'dot'), k);
const tag = (k, text = categories[k]) => color(h('span', 'tag', text), k);
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(svg.namespaceURI, 'path');
  path.setAttribute('d', icons[name === 'running' ? 'wait' : name]);
  svg.append(path);
  return svg;
}
function button(cls, fn, ...children) {
  const b = h('button', cls, ...children);
  b.onclick = fn;
  return b;
}
function translatable(el) {
  el.dataset.translate = '';
  return el;
}
function stepBody(step, ...children) {
  const el = translatable(div('', ...children));
  el.traceStep = step;
  return el;
}
function translateButton() {
  const b = h('button', 'btn');
  b.dataset.translateToggle = '';
  return b;
}
function link(href, ...children) {
  const a = h('a', 'link', ...children);
  a.href = href;
  return a;
}
function menu(name, items, current, change) {
  const el = h('select', '');
  el.setAttribute('aria-label', name);
  for (const [id, text] of items) el.add(new Option(text, id, false, id === current));
  el.onchange = () => change(items[el.selectedIndex][0]);
  return el;
}
function agentSelect(name, current, exclude, fn) {
  return menu(
    name,
    names.map((n, i) => [i, n]).filter(([i]) => i !== exclude),
    current,
    fn,
  );
}
function actor(a) {
  const mark = h('span', 'monogram a' + a, ['C', '›_', 'π', 'M'][a]);
  mark.setAttribute('aria-hidden', 'true');
  const el = h('span', 'actor', mark, names[a]);
  el.title = board.sources.find((s) => s.agent === agents[a])?.profile || '本组暂无该 Agent';
  return el;
}
function notify(text) {
  const toast = document.getElementById('toast');
  toast.textContent = text;
  clearTimeout(timer);
  timer = setTimeout(() => toast.replaceChildren(), 5000);
}
async function api(url, payload) {
  const res = await fetch(
    url,
    payload ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) } : {},
  );
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || '请求失败');
  return data;
}
function popup(text, content, short = false) {
  modal.className = short ? 'short' : '';
  delete modal.dataset.trace;
  const close = button('x', () => modal.close(), icon('x'));
  close.setAttribute('aria-label', '关闭');
  const head = h('h2', '', text);
  head.id = 'dialog-title';
  modal.replaceChildren(div('row between', head, div('flex', board.can_edit && content.querySelector('[data-translate]') && translateButton(), close)), content);
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
function emptyScope() {
  return { priority: new Set(), group: new Set(), levels: agents.map(() => new Set()) };
}
const scoped = () => scope.priority.size > 0 || scope.group.size > 0 || scope.levels.some((set) => set.size);
const levelOf = (task, a) => board.grades[task].agents[agents[a]].level;
const allows = (set, value) => !set.size || set.has(value);
function gradedTasks(facet) {
  return Object.keys(board.grades).filter(
    (task) =>
      (facet === 'priority' || allows(scope.priority, board.grades[task].priority)) &&
      (facet === 'group' || allows(scope.group, board.grades[task].group)) &&
      scope.levels.every((set, a) => facet === a || allows(set, levelOf(task, a))),
  );
}
function toggle(set, value) {
  if (!set.delete(value)) set.add(value);
  rescope();
}
function clearScope() {
  scope = emptyScope();
  rescope();
}
function rescope() {
  criteria = {};
  prepare();
  render();
}
function prepare() {
  const tasks = new Set(gradedTasks());
  traces = board.trials.filter((r) => tasks.has(r.task));
  const grouped = new Map(),
    lookup = new Map();
  for (const r of traces) {
    r.a = agents.indexOf(r.agent);
    r.key = JSON.stringify([r.job, r.trial]);
    lookup.set(r.key, r);
    if (!grouped.has(r.task)) grouped.set(r.task, [[], [], [], []]);
    grouped.get(r.task)[r.a].push(r);
  }
  rows = [];
  for (const [task, lists] of grouped) {
    const attempts = new Map();
    for (const list of lists) {
      list.sort((x, y) => (x.attempt_number || 0) - (y.attempt_number || 0) || x.trial.localeCompare(y.trial));
      for (const r of list) {
        let n = r.attempt_number || 1;
        while (attempts.get(n)?.cells[r.a]) n++;
        if (!attempts.has(n)) attempts.set(n, { task, n, cells: Array(4).fill(null) });
        r.row = attempts.get(n);
        r.attempt = n;
        r.row.cells[r.a] = r;
      }
    }
    rows.push(...[...attempts.values()].sort((a, b) => a.n - b.n));
  }
  rows.sort((a, b) => a.task.localeCompare(b.task) || a.n - b.n);
  rows.forEach((row, i) => (row.index = i));
  const modes = new Map();
  for (const p of board.patterns) {
    const key = JSON.stringify([p.name, p.mechanism]);
    if (!modes.has(key)) modes.set(key, { ...p, key, items: new Set() });
    for (const t of p.hits) {
      const r = lookup.get(JSON.stringify([p.job, t]));
      if (r) modes.get(key).items.add(r);
    }
  }
  patterns = [...modes.values()].sort((a, b) => b.items.size - a.items.size);
  if (criteria.pattern && !modes.has(criteria.pattern)) criteria = {};
  selected = lookup.get(selected?.key);
}
function matches(r) {
  const { kind, code, agent, pattern, task, unreviewed } = criteria;
  return (
    r &&
    (!task || r.task === task) &&
    (!unreviewed || r.needs_review) &&
    (!kind || cat(r) === kind) &&
    (!code || code === r.code) &&
    (agent == null || r.a === agent) &&
    (!pattern || patterns.some((p) => p.key === pattern && p.items.has(r)))
  );
}
function outcome(row) {
  const a = row.cells[target],
    b = row.cells[baseline];
  if (!a || !b || [cat(a), cat(b)].includes('running')) return 'missing';
  if ([cat(a), cat(b)].includes('env')) return 'excluded';
  if (a.status === 'invalid' || b.status === 'invalid') return 'missing';
  if (cat(a) === 'pass') return cat(b) === 'pass' ? 'both' : 'gain';
  return cat(b) === 'pass' ? 'loss' : 'failed';
}
const canDiscover = (items) => items.some((r) => r.scannable && r.code !== 'pass');
const unreviewed = () => traces.filter((r) => r.needs_review);
const profileIds = () => Object.fromEntries(board.sources.map((s) => [s.agent, s.profile]));
const passed = (row) => count('pass', row.cells.filter(Boolean));
function visible() {
  const result = rows.filter((row) => (!criteria.gap || outcome(row) === criteria.gap) && row.cells.some(matches));
  if (sort === 'fails') {
    const failed = (row) => row.cells.filter((r) => r && !['running', 'pass'].includes(cat(r))).length;
    result.sort((a, b) => failed(b) - failed(a));
  }
  if (sort === 'attempt') result.sort((a, b) => a.n - b.n);
  return result;
}
function filter(next) {
  criteria = next;
  if (!matches(selected)) selected = null;
  render();
  const area = document.querySelector('.gridbox,.inspection');
  if (area && (area.getBoundingClientRect().top < 0 || area.getBoundingClientRect().top > innerHeight * 0.7))
    area.scrollIntoView();
}
function filters() {
  return div(
    'filters',
    button(!Object.keys(criteria).length ? 'active' : '', () => filter({}), '全部', h('em', '', traces.length)),
    keys().map((k) =>
      button(
        criteria.kind === k ? 'active' : '',
        () => filter({ kind: k }),
        color(h('span', '', icon(k)), k),
        categories[k],
        h('em', '', count(k)),
      ),
    ),
  );
}
function selection() {
  if (!Object.keys(criteria).length) return null;
  const c = criteria;
  return div(
    'selection between',
    h(
      'span',
      '',
      [c.unreviewed && '待人工确认', c.task, gaps[c.gap], names[c.agent], categories[c.kind], c.code, patterns.find((p) => p.key === c.pattern)?.name]
        .filter(Boolean)
        .join(' · '),
      '　',
      visible().length,
      ' 行',
    ),
    button('link', () => filter({}), '清除', icon('x')),
  );
}
function sorting() {
  return menu(
    '排序',
    [
      ['default', '按题目'],
      ['fails', '失败最多'],
      ['attempt', '按尝试序号'],
    ],
    sort,
    (value) => {
      sort = value;
      render();
    },
  );
}
function patternButton() {
  return button('btn', () => showPatterns(patterns[0]), icon('waves'), '错误模式', h('em', '', patterns.length));
}
function matrix(data, order = [0, 1, 2, 3]) {
  if (!data.length)
    return div(
      'empty stack',
      '没有匹配记录',
      button('btn', () => filter({}), '清除筛选'),
    );
  const col = (a) => (view === 2 && a === target ? 'focused' : '');
  const head = h(
    'tr',
    '',
    h('th', '', '任务 / 尝试'),
    order.map((a) => h('th', col(a), actor(a))),
    view === 1 && h('th', '', '通过数'),
  );
  const body = data.map((row) => {
    const cells = order.map((a) => {
      const r = row.cells[a];
      const name = h('span', 'mobile', names[a]);
      if (!r) return h('td', col(a), div('cell muted', name, '缺测'));
      const k = cat(r);
      const value = view === 3 && board.taxonomy[r.code] ? h('span', 'mono', r.code) : label(r);
      const b = button(
        'cell ' + k + (matches(r) ? '' : ' dim') + (view === 3 && selected === r ? ' chosen' : ''),
        () => (view === 3 ? pick(r) : detail(r)),
        name,
        h('span', 'value', icon(k), value, r.source === 'manual' && h('sup', '', '人工')),
      );
      b.title = names[a] + ' · ' + title(r) + ' · ' + label(r) + ' · ' + r.code;
      b.setAttribute('aria-label', b.title);
      return h('td', col(a), color(b, k));
    });
    return h(
      'tr',
      view === 3 && selected?.row === row ? 'current' : '',
      h('td', 'name', h('span', 'serial', fmt(row.index + 1)), row.task, small(' #' + row.n)),
      cells,
      view === 1 && h('td', 'ratio', bold(passed(row)), ' / ' + row.cells.filter(Boolean).length),
    );
  });
  return h('table', 'matrix', h('thead', '', head), h('tbody', '', body));
}
function distribution() {
  const total = traces.length,
    ks = keys();
  const dial = div('dial', div('', bold(total), small('条 Trace')));
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 148 148');
  let offset = 0;
  const legend = ks.map((k) => {
    const size = count(k),
      n = (size * 100) / total;
    const circle = document.createElementNS(svg.namespaceURI, 'circle');
    for (const [attr, v] of Object.entries({
      cx: 74,
      cy: 74,
      r: 61,
      pathLength: 100,
      fill: 'none',
      stroke: 'var(--' + k + ')',
      'stroke-width': 12,
      'stroke-dasharray': n - Math.min(n * 0.2, 0.65) + ' 100',
      'stroke-dashoffset': -offset,
    }))
      circle.setAttribute(attr, v);
    svg.append(circle);
    offset += n;
    return button(
      'key',
      () => filter({ kind: k }),
      dot(k),
      h('span', '', categories[k]),
      bold(size),
      small(pct(size, total)),
    );
  });
  dial.prepend(svg);
  const tracks = names.map((_, a) => {
    const set = traces.filter((r) => r.a === a),
      num = count('pass', set);
    const bars = ks
      .filter((k) => count(k, set))
      .map((k) => {
        const bar = color(
          button('bar', () => filter({ agent: a, kind: k })),
          k,
        );
        bar.style.flex = count(k, set);
        bar.title = names[a] + ' · ' + categories[k] + ' ' + count(k, set);
        bar.setAttribute('aria-label', bar.title);
        return bar;
      });
    return div(
      'track',
      actor(a),
      div('strip', bars),
      h('span', 'rate', num + '/' + set.length),
      bold(pct(num, set.length)),
    );
  });
  return div(
    'summary panel',
    div('aggregate', dial, div('legend', legend)),
    div('ranking', div('between', h('h2', '', 'Agent 表现'), small('通过数　　通过率')), tracks),
  );
}
function pivot() {
  const sets = new Map();
  for (const r of traces.filter(matches)) {
    if (!sets.has(r.code)) sets.set(r.code, []);
    sets.get(r.code).push(r);
  }
  const groups = [...sets.values()].sort((a, b) => b.length - a.length);
  return div(
    'pivot',
    div('pivotrow', bold('分类 / 点击查看题目'), names.map(bold), bold('合计')),
    groups.map((set) => {
      const r = set[0],
        k = cat(r);
      function drill(agent) {
        axis = 'tasks';
        filter({ agent, code: r.code });
      }
      return div(
        'pivotrow',
        div('', dot(k), ' ', bold(label(r)), board.taxonomy[r.code] && small(' ' + r.code)),
        names.map((name, a) => {
          const num = set.filter((x) => x.a === a).length;
          const b = color(
            button('bucket', () => drill(a), small(name), num || '–'),
            k,
          );
          b.disabled = !num;
          b.style.setProperty('--strength', Math.min(45, 8 + (num / groups[0].length) * 55) + '%');
          return b;
        }),
        button('sum', () => drill(null), bold(set.length)),
      );
    }),
  );
}
function facet(set, value, name, tone, n) {
  const on = set.has(value);
  const b = color(
    button('facet' + (on ? ' on' : ''), () => toggle(set, value), dot(tone), name, h('em', '', n)),
    tone,
  );
  b.setAttribute('aria-pressed', on);
  return b;
}
function priorityCards() {
  const tasks = gradedTasks('priority');
  return div(
    'priorities',
    Object.entries(priorities).map(([id, text]) => {
      const members = new Set(tasks.filter((task) => board.grades[task].priority === id));
      const waiting = board.trials.filter((r) => r.a === metacodes && r.code === 'wait' && members.has(r.task)).length;
      const on = scope.priority.has(id);
      const b = button(
        'priority ' + id + (on ? ' on' : ''),
        () => toggle(scope.priority, id),
        h('span', 'between', h('span', 'level', id), h('span', '', bold(members.size), ' 题')),
        h('span', 'reason', text),
        small('MetaCodes 待分析 ' + waiting + ' 条'),
      );
      b.setAttribute('aria-pressed', on);
      return b;
    }),
  );
}
function groupFilters() {
  const tasks = gradedTasks('group');
  return div(
    'facetrow',
    h('span', 'actor', '对照结论'),
    Object.entries(groups).map(([id, [name, tone, text]]) => {
      const b = facet(scope.group, id, name, tone, tasks.filter((task) => board.grades[task].group === id).length);
      b.title = text;
      return b;
    }),
  );
}
function levelFilters() {
  return div(
    'facets',
    groupFilters(),
    gradeColumns.map((a) => {
      const tasks = gradedTasks(a);
      return div(
        'facetrow',
        actor(a),
        Object.entries(levels).map(([id, [name, tone]]) =>
          facet(scope.levels[a], id, name, tone, tasks.filter((task) => levelOf(task, a) === id).length),
        ),
      );
    }),
  );
}
function byGrade(x, y) {
  const severity = { none: 0, some: 1, all: 2 };
  const stablePeers = (task) => peerAgents.filter((a) => levelOf(task, a) === 'all').length;
  return (
    board.grades[x].priority.localeCompare(board.grades[y].priority) ||
    severity[levelOf(x, metacodes)] - severity[levelOf(y, metacodes)] ||
    stablePeers(y) - stablePeers(x) ||
    x.localeCompare(y)
  );
}
function openTask(task, agent) {
  view = 3;
  selected = other = null;
  filter({ task, agent });
}
function gradeTable() {
  const tasks = gradedTasks().sort(byGrade);
  if (!tasks.length)
    return div(
      'empty stack',
      '没有符合当前组合的题目',
      button('btn', clearScope, '清除筛选'),
    );
  const head = h(
    'tr',
    '',
    h('th', '', '题目'),
    gradeColumns.map((a) => h('th', '', actor(a))),
    h('th', '', '四者待分析'),
  );
  const body = tasks.map((task) => {
    const grade = board.grades[task];
    const cells = gradeColumns.map((a) => {
      const { level, passes, scored } = grade.agents[agents[a]];
      const [name, tone] = levels[level];
      const b = button(
        'cell',
        () => openTask(task, a),
        h('span', 'mobile', names[a]),
        h('span', 'value', dot(tone), name, small(passes + '/' + scored)),
      );
      b.setAttribute('aria-label', names[a] + ' · ' + task + ' · ' + name + ' · 有效尝试通过 ' + passes + '/' + scored);
      return h('td', '', color(b, tone));
    });
    const waiting = count('wait', traces.filter((r) => r.task === task));
    return h(
      'tr',
      '',
      h(
        'td',
        'name',
        h('span', 'level ' + grade.priority, grade.priority),
        task,
        ' ',
        ['others_pass', 'none_pass'].includes(grade.group) && tag(groups[grade.group][1], groups[grade.group][0]),
      ),
      cells,
      h('td', 'ratio', bold(waiting), ' 条'),
    );
  });
  return h('table', 'matrix', h('thead', '', head), h('tbody', '', body));
}
function grading() {
  return [
    priorityCards(),
    div(
      'panel gradefilter',
      div('between wrap', h('h2', '', '按各 Agent 通过情况筛选'), small('同一行多选为「或」，不同行之间为「且」')),
      levelFilters(),
    ),
    div(
      'results',
      div(
        'between wrap toolbar',
        h('h2', '', '题目 ', h('em', '', gradedTasks().length)),
        small('通过数 / 有效尝试数 · 无效和运行中的尝试不计入'),
      ),
      div('panel gridbox', gradeTable()),
    ),
  ];
}
function scopeText() {
  const parts = [...scope.priority].sort();
  if (scope.group.size) parts.push([...scope.group].map((id) => groups[id][0]).join('或'));
  scope.levels.forEach((set, a) => {
    if (set.size) parts.push(names[a] + ' ' + [...set].map((id) => levels[id][0]).join('或'));
  });
  return parts.join(' · ') || '全部共同题目';
}
function scopeStrip() {
  if (!scoped()) return null;
  return div(
    'pending between',
    '范围：' + scopeText() + ' · ' + gradedTasks().length + ' / ' + Object.keys(board.grades).length + ' 题',
    button('link', clearScope, '清除', icon('x')),
  );
}
function showIncomplete() {
  popup(
    '未纳入分级的题目',
    div(
      'pad stack',
      h('p', 'muted', '下列题目还有 Agent 没跑出有效结果（尚未运行、运行中，或只有环境、供应商等无效结果），补齐后会自动纳入。'),
      Object.entries(board.incomplete).map(([task, missing]) =>
        div('note', bold(task), h('p', '', '缺：' + missing.map((agent) => names[agents.indexOf(agent)]).join('、'))),
      ),
    ),
    true,
  );
}
function overview() {
  const tabs = [
    ['tasks', '逐题对照', 'scope'],
    ['codes', '分类汇总', 'graph'],
  ].map(([key, name, i]) =>
    button(
      axis === key ? 'active' : '',
      () => {
        axis = key;
        render();
      },
      icon(i),
      name,
    ),
  );
  return [
    distribution(),
    div(
      'results',
      div('between wrap', div('switch', tabs), div('actions', axis === 'tasks' && sorting(), patternButton())),
      div('panel gridbox', selection(), axis === 'tasks' ? matrix(visible()) : pivot()),
    ),
  ];
}
function contrast() {
  const order = [target, baseline, ...[0, 1, 2, 3].filter((i) => i !== target && i !== baseline)];
  const data = visible();
  const losses = rows.filter((row) => outcome(row) === 'loss').map((row) => row.cells[target]);
  const result = Object.keys(gaps)
    .map((k) => [k, rows.filter((row) => outcome(row) === k).length])
    .filter(([k, n]) => n || k !== 'missing');
  const swap = () => {
    [target, baseline] = [baseline, target];
    filter({});
  };
  const flip = button('quiet', swap, icon('duel'));
  flip.setAttribute('aria-label', '交换目标与对照');
  const chooser = div(
    'choose',
    h(
      'label',
      '',
      '目标',
      agentSelect('目标 Agent', target, null, (a) => {
        if (a === baseline) baseline = target;
        target = a;
        filter({});
      }),
    ),
    flip,
    h(
      'label',
      '',
      '对照',
      agentSelect('对照 Agent', baseline, target, (a) => {
        baseline = a;
        filter({});
      }),
    ),
  );
  const chart = div(
    'gaps',
    result.map(([k, n]) => {
      const meter = h(
        'span',
        'meter',
        Array.from({ length: 16 }, (_, i) =>
          h('i', i < (n ? Math.max(1, Math.round((n * 16) / rows.length)) : 0) ? 'lit' : ''),
        ),
      );
      return button(
        'gap ' + k + (criteria.gap === k ? ' on' : ''),
        () => filter(criteria.gap === k ? {} : { gap: k }),
        h('span', 'gapname', gaps[k]),
        bold(n),
        meter,
      );
    }),
  );
  const groups = [...new Set(losses.map((r) => r.code))]
    .map((c) => losses.filter((r) => r.code === c))
    .sort((a, b) => b.length - a.length);
  const causes = groups.map((set) => {
    const bar = h('i', '');
    bar.style.width = (set.length / losses.length) * 100 + '%';
    const r = set[0];
    return color(
      button(
        'cause',
        () => filter({ agent: target, gap: 'loss', code: r.code }),
        h('span', 'grow', h('span', 'between', label(r), bold(set.length)), h('span', 'scale', bar)),
      ),
      cat(r),
    );
  });
  const modes = patterns
    .map((p) => {
      const n = losses.filter((r) => p.items.has(r)).length;
      return (
        n &&
        button(
          'lineitem',
          () => filter({ agent: target, gap: 'loss', pattern: p.key }),
          h('span', 'grow break', p.name),
          bold(n),
          icon('right'),
        )
      );
    })
    .filter(Boolean);
  const side = h(
    'aside',
    '',
    div('between toolbar', h('h2', '', '差异归因'), patternButton()),
    div(
      'panel gridbox',
      div(
        'pad stack',
        h('h3', '', '仅对照通过 ', h('em', '', losses.length + ' 次')),
        small(names[baseline] + ' 通过，' + names[target] + ' 未通过'),
        causes,
      ),
      div('pad divider', h('h3', '', '命中的错误模式'), modes.length ? modes : small('暂无命中')),
      div('pad divider stack', h('h3', '', '全部 Trace'), filters()),
    ),
  );
  return [
    div(
      'panel duel',
      div('between wrap duelhead', chooser, small('按题目和尝试序号配对 · 环境单列 · 缺测、无效及运行中不计胜负')),
      chart,
    ),
    div(
      'compare results',
      div(
        'grow',
        div('between toolbar', h('h2', '', '同题结果 ', h('em', '', data.length)), sorting()),
        div('panel gridbox', selection(), matrix(data, order)),
      ),
      side,
    ),
  ];
}
function pick(r) {
  selected = r;
  other = null;
  render();
  if (innerWidth <= 960) document.querySelector('.work')?.scrollIntoView();
}
function preview(r, limit = 3) {
  const area = div('stack', small('读取步骤…'));
  const params = new URLSearchParams({ job: r.job, trial: r.trial });
  if (r.finding?.critical_step != null) params.set('step', r.finding.critical_step);
  r.preview ??= api('/api/fa/steps?' + params);
  r.preview
    .then((detail) => {
      const steps = detail.steps || [];
      const critical = r.finding?.critical_step;
      const idx = steps.findIndex((s) => s.id === critical);
      const start = idx < 0 ? Math.max(0, steps.length - limit) : Math.max(0, Math.min(idx - 1, steps.length - limit));
      area.replaceChildren(
        ...steps.slice(start, start + limit).map((s) => {
          const text = s.text;
          const cap = limit === 3 ? 155 : 500;
          return div(
            'event' + (idx >= 0 && s.id === critical ? ' keyevent' : ''),
            small('STEP ' + s.id + ' · ' + s.source),
            stepBody(s.step, h('p', 'excerpt', text.slice(0, cap) + (text.length > cap ? '…' : '') || '无文本内容')),
          );
        }),
      );
      if (!steps.length) area.append(small('未记录步骤 · ' + (r.cause || r.status)));
    })
    .catch(() => {
      delete r.preview;
      area.replaceChildren(small('暂时无法读取步骤，请打开完整 Trace 核对'));
    });
  return area;
}
function lane(r) {
  if (!r) return div('lane', small('本次没有对照记录'));
  return color(
    h(
      'article',
      'lane',
      actor(r.a),
      tag(cat(r), label(r)),
      preview(r),
      link(traceUrl(r), '完整 Trace ', icon('arrow')),
    ),
    cat(r),
  );
}
function inspector() {
  const data = visible(),
    pool = data.flatMap((row) => row.cells.filter(matches));
  if (!data.includes(selected?.row)) {
    selected = pool.find((r) => r.finding?.critical_step != null) || pool.find((r) => cat(r) !== 'pass') || pool[0];
    other = null;
  }
  const toolbar = div('between wrap toolbar', filters(), div('actions', sorting(), patternButton()));
  const table = div('panel', selection(), matrix(data));
  requestAnimationFrame(() => {
    const current = table.querySelector('.chosen');
    if (current && table.scrollHeight > table.clientHeight) {
      table.scrollTop =
        current.getBoundingClientRect().top - table.getBoundingClientRect().top - table.clientHeight / 2;
    }
  });
  if (!selected) return [toolbar, table];
  const r = selected,
    peers = r.row.cells.filter((x) => x && x !== r);
  const peer =
    peers.find((x) => x.a === other) || peers.find((x) => (cat(r) === 'pass') !== (cat(x) === 'pass')) || peers[0];
  const next = pool[(pool.indexOf(r) + 1) % pool.length];
  const match = patterns.find((p) => p.items.has(r));
  const work = div(
    'panel work',
    button(
      'link return',
      () => document.querySelector('.chosen')?.scrollIntoView({ block: 'center' }),
      icon('back'),
      '返回矩阵',
    ),
    div(
      'pad stack',
      div(
        'between wrap',
        h('span', 'eyebrow', '尝试 #' + r.attempt),
        next && next !== r && button('link', () => pick(next), '下一条', icon('arrow')),
      ),
      h('h2', '', r.task),
      h('p', 'muted', names[r.a] + ' · ' + r.job),
    ),
    div(
      'divider pad stack',
      div(
        'between wrap',
        h('h3', '', '关键步骤 / 末尾步骤'),
        peer &&
          menu(
            '对照 Trace',
            peers.map((x) => [x.a, names[x.a]]),
            peer.a,
            (v) => {
              other = v;
              render();
            },
          ),
      ),
      div('lanes', lane(r), lane(peer)),
    ),
    div(
      'pad divider stack',
      div(
        'between wrap',
        div('flex', tag(cat(r)), bold(label(r))),
        button('link', () => detail(r), '查看归因', icon('right')),
      ),
      translatable(h('p', 'muted', explanation(r))),
      match && button('link', () => showPatterns(match), icon('waves'), match.name, ' · ' + match.items.size + ' 条'),
    ),
  );
  return [toolbar, div('inspection', table, work)];
}
function explanation(r) {
  if (r.source === 'rule') return '环境规则命中 · ' + r.cause;
  if (r.source === 'missing') return '没有可核对的 Agent 步骤，请人工复核。' + (r.cause || '');
  return (
    r.finding?.rationale ||
    r.finding?.abstention_reason ||
    r.finding?.causal_chain?.[0] ||
    r.cause ||
    (r.source === 'manual' && '已人工确认，没有模型归因。') ||
    { pass: '验证通过，作为对照样本', wait: '等待模型分析', running: '评测中' }[cat(r)] ||
    '暂无归因'
  );
}
function duration(seconds) {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return Math.round(seconds) + ' 秒';
  return minutes < 60 ? minutes + ' 分钟' : Math.floor(minutes / 60) + ' 小时 ' + (minutes % 60) + ' 分钟';
}
function runEnd(r) {
  const used = [r.turns != null && r.turns + ' 轮', r.agent_seconds != null && '用时 ' + duration(r.agent_seconds)];
  return r.run_end && small(['结束方式：' + runEnds[r.run_end], ...used.filter(Boolean)].join(' · '));
}
function showPatterns(p) {
  if (!p) {
    popup('错误模式', div('pad stack', '当前评测结果暂无命中。可在「开始分析」中勾选探索错误模式。'), true);
    return;
  }
  const list = div(
    'patternlist',
    patterns.map((x) =>
      button(x === p ? 'active' : '', () => showPatterns(x), h('span', 'grow break', x.name), bold(x.items.size)),
    ),
  );
  const hits = [...p.items].map((r) =>
    button(
      'lineitem',
      () => detail(r),
      h('span', 'mono grow break', title(r)),
      bold(names[r.a]),
      tag(cat(r), board.taxonomy[r.code] ? r.code : label(r)),
      icon('right'),
    ),
  );
  popup(
    '错误模式 · 当前范围',
    div(
      'patternbox',
      list,
      div(
        'stack pad',
        h('h2', 'break', p.name),
        translatable(h('p', 'muted', p.description || '')),
        p.mechanism && translatable(div('note', p.mechanism)),
        link('/#/fa/' + encodeURIComponent(p.analysis), '查看检测器与裁判记录', icon('arrow')),
        h('h3', '', '命中 ' + hits.length + ' 条'),
        div('', hits),
        button(
          'btn primary',
          () => {
            modal.close();
            axis = 'tasks';
            filter({ pattern: p.key });
          },
          '在矩阵查看',
          icon('arrow'),
        ),
      ),
    ),
  );
}
function reviewState(r) {
  if (r.source === 'manual') return div('flex', tag('pass', '已人工确认'), r.revision && small(findingSources.claude));
  if (r.needs_review) return div('flex', tag('review', '待人工确认'), small(findingSources[r.source]));
  return null;
}
function selectCommand(field) {
  field.focus();
  field.select();
  return document.execCommand('copy');
}
function claudeCommand(command) {
  const field = h('input', 'command');
  field.readOnly = true;
  field.value = command;
  field.setAttribute('aria-label', 'Claude Code 启动命令');
  const status = small('');
  const copy = () => {
    status.textContent = selectCommand(field) ? '已复制。' : '请手动复制选中的命令。';
  };
  return {
    copy,
    element: div(
      'note stack',
      h('p', '', '在运行工作台的机器上打开终端，粘贴执行：'),
      div('flex', field, button('btn', copy, '复制')),
      status,
      small('让 Claude Code 保存修改后，回到此页会自动显示新的归因，再由你确认。'),
    ),
  };
}
function claudeEntry(r) {
  const area = div('stack');
  const error = small('');
  const open = button('btn', prepareSession, '在 Claude Code 中继续');
  async function prepareSession() {
    open.disabled = true;
    error.textContent = '正在准备 Trace 和对照记录…';
    try {
      const { command } = await api('/api/fa/continue', {
        suite: board.suite,
        model: board.model,
        profiles: profileIds(),
        job: r.job,
        trial: r.trial,
      });
      continued = { key: r.key, revision: r.revision };
      const { element, copy } = claudeCommand(command);
      area.replaceChildren(element);
      copy();
    } catch (e) {
      error.textContent = e.message;
      open.disabled = false;
    }
  }
  area.append(open, error);
  return area;
}
async function showContinued() {
  if (!continued) return;
  await showNewResults();
  const r = traces.find((x) => x.key === continued.key);
  if (!r || r.revision === continued.revision) return;
  continued.revision = r.revision;
  if (modal.open && modal.dataset.trace === r.key) detail(r);
  notify('Claude Code 已更新归因，请人工确认');
}
function editor(r) {
  const items = [
    ['review', '待复核 · 证据不足'],
    ['env', '环境 · 未细分'],
    ...Object.entries(board.taxonomy).map(([k, t]) => [k, categories[t.category] + ' / ' + t.name_zh + ' · ' + k]),
  ];
  const form = div(
    'panel pad stack',
    h('h3', '', '归因与分类'),
    reviewState(r),
    div('flex', tag(cat(r)), bold(label(r))),
    runEnd(r),
    translatable(h('p', 'muted', explanation(r))),
  );
  if (!board.can_edit || ['pass', 'running'].includes(cat(r))) return form;
  const waiting = unreviewed().filter((x) => x !== r);
  const next = waiting.find((x) => x.row.index >= r.row.index) || waiting[0];
  const apply = button('btn primary', () => save(input.value));
  const advance = next && button('btn', () => save(input.value, next.key));
  const input = menu('分类', items, r.code, describe);
  if (r.code === 'wait') input.selectedIndex = -1;
  const undo = button('link', () => save(null), '撤销人工确认');
  const error = small('');
  function describe() {
    const action = input.value === r.code ? '确认分类' : '改为此分类并确认';
    apply.textContent = action;
    apply.disabled = !input.value || (r.source === 'manual' && input.value === r.code);
    if (advance) {
      advance.textContent = '确认，看下一条';
      advance.disabled = apply.disabled;
    }
  }
  async function save(value, nextKey) {
    apply.disabled = undo.disabled = true;
    if (advance) advance.disabled = true;
    try {
      await api('/api/fa/review', { job: r.job, trial: r.trial, code: value, revision: r.revision });
      modal.close();
      if (view !== 3 && !matches({ ...r, code: value, needs_review: false })) criteria = {};
      await load();
      notify('已保存复核结果');
      const following = traces.find((x) => x.key === nextKey);
      if (following) detail(following);
    } catch (e) {
      error.textContent = e.message;
      undo.disabled = false;
      describe();
    }
  }
  describe();
  form.append(
    h('label', '', '分类 · ' + Object.keys(board.taxonomy).length + ' 个细类', input),
    div('flex wrap', apply, advance, r.source === 'manual' && undo),
    error,
    div('divider'),
    claudeEntry(r),
  );
  return form;
}
function findingNotes(f) {
  return div(
    'note',
    translatable(h('p', '', f.rationale || f.abstention_reason || '')),
    (f.causal_chain || []).map((item) => translatable(h('p', '', item))),
    (f.citations || []).map((c) => div('terminal', (c.artifact || c.step || '') + ' ' + c.quote)),
    f.counterfactual && translatable(h('p', '', f.counterfactual)),
  );
}
function detail(r) {
  const f = r.finding;
  const evidence = color(
    div(
      'panel pad stack',
      h('h2', '', title(r)),
      small(names[r.a] + ' · ' + r.trial),
      h('h3', '', f?.critical_step != null ? '关键步骤 ' + f.critical_step : '末尾步骤'),
      preview(r, 4),
      link(traceUrl(r), '打开完整 Trace', icon('arrow')),
    ),
    cat(r),
  );
  if (f) {
    evidence.append(
      h('h3', '', (r.revision ? 'Claude Code 修订 · ' : '原始归因 · ') + (f.code || '弃权')),
      findingNotes(f),
      r.original
        ? h('details', '', h('summary', '', 'AutoFA 原始归因 · ' + (r.original.code || '弃权')), findingNotes(r.original))
        : '',
      f.peers?.length > 0
        ? div(
            'flex wrap',
            small('归因时对照了'),
            f.peers.map((p) =>
              link(traceUrl(p), names[agents.indexOf(p.agent)] + (p.status === 'pass' ? ' · 通过' : ' · 未通过')),
            ),
          )
        : '',
      r.analysis ? link('/#/fa/' + encodeURIComponent(r.analysis), '查看分析记录', icon('arrow')) : '',
    );
  }
  const peers = div(
    'panel pad',
    h('h3', '', '同题对照'),
    r.row.cells
      .filter(Boolean)
      .map((x) => button('peer' + (x === r ? ' current' : ''), () => detail(x), names[x.a], tag(cat(x), label(x)))),
  );
  const modes = patterns
    .filter((p) => p.items.has(r))
    .map((p) => button('lineitem', () => showPatterns(p), icon('waves'), h('span', 'grow break', p.name)));
  popup(
    'Trace 详情',
    div('detail', evidence, h('aside', 'stack', editor(r), peers, modes.length > 0 && div('panel pad', modes))),
  );
  modal.dataset.trace = r.key;
}
function start() {
  const pendingAgents = agents.map((_, a) => a).filter((a) => traces.some((r) => r.a === a && r.code === 'wait'));
  const chosen = new Set(pendingAgents.includes(metacodes) || !pendingAgents.length ? [metacodes] : pendingAgents);
  let harness = board.refresh?.harness || 'claude';
  const engine = () => harnesses.find(([id]) => id === harness)[1];
  const summary = h('span', '');
  const hint = small('');
  const discoverText = h('span', '');
  const error = small('');
  const checkbox = h('input', '');
  checkbox.type = 'checkbox';
  const queue = new Set(board.queue);
  const queueOnly = h('input', '');
  queueOnly.type = 'checkbox';
  queueOnly.checked = !scoped() && queue.size > 0;
  const queueText = h('span', '');
  const chosenTraces = () => traces.filter((r) => chosen.has(r.a));
  const pending = (r) => r.code === 'wait' && (!queueOnly.checked || queue.has(r.task));
  const targets = () => chosenTraces().filter((r) => pending(r) || (checkbox.checked && r.scannable));
  const launch = button('btn primary', submit, '确认开始分析');
  function describe() {
    const items = chosenTraces(),
      n = items.filter(pending).length,
      left = count('wait', items) - n,
      nobody = items.filter((r) => r.code === 'wait' && board.grades[r.task].group === 'none_pass').length;
    queueText.textContent =
      '只归因调优队列：MetaCodes 没有通过、至少一个对照 Agent 通过过的题' +
      (left ? '。范围内另有 ' + left + ' 条待分析记录不归因' + (nobody ? '，其中 ' + nobody + ' 条属于谁都没过的题' : '') : '');
    checkbox.disabled = !canDiscover(items);
    if (checkbox.disabled) checkbox.checked = false;
    launch.disabled = !targets().some((r) => r.code !== 'pass');
    summary.textContent =
      (n ? '将调用 ' + engine() + ' 归因 ' + n + ' 条待分析记录。' : '所选范围没有待分析记录，可单独探索错误模式。') +
      '将消耗工作台上 ' + engine() + ' 的订阅额度。';
    discoverText.textContent = '探索错误模式并扫描 ' + items.filter((r) => r.scannable).length + ' 条 Trace';
    hint.textContent =
      '探索会额外调用 ' + engine() + '。选取成功和失败样本较充足的一份作业探索一轮，再将检测器应用到其他作业。';
  }
  checkbox.onchange = queueOnly.onchange = describe;
  async function submit() {
    launch.disabled = true;
    error.textContent = '正在检查 ' + engine() + ' 是否已登录…';
    const jobs = {};
    for (const r of targets()) (jobs[r.job] ??= []).push(r.trial);
    try {
      board.refresh = await api('/api/fa/start', {
        suite: board.suite,
        model: board.model,
        profiles: profileIds(),
        jobs,
        discover: checkbox.checked,
        queue_only: queueOnly.checked,
        harness,
      });
      modal.close();
      render();
      monitor();
    } catch (e) {
      error.textContent = e.message;
      launch.disabled = false;
    }
  }
  const agentChoices = agents.map((_, a) => {
    const input = h('input', '');
    input.type = 'checkbox';
    input.checked = chosen.has(a);
    input.onchange = () => {
      if (input.checked) chosen.add(a);
      else chosen.delete(a);
      describe();
    };
    const waiting = count('wait', traces.filter((r) => r.a === a));
    return h('label', 'discover', input, names[a], h('em', '', '待分析 ' + waiting));
  });
  describe();
  popup(
    '开始分析',
    div(
      'pad stack',
      h('h3', '', board.suite + ' · ' + board.model),
      div('note', '题目范围：' + scopeText() + ' · ' + gradedTasks().length + ' 题'),
      div('stack', small('分析哪些 Agent 的 Trace'), agentChoices),
      h('label', 'discover', queueOnly, queueText),
      h(
        'label',
        'stack',
        '分析引擎',
        menu('分析引擎', harnesses, harness, (id) => {
          harness = id;
          describe();
        }),
      ),
      div('note', summary),
      h('p', 'muted', '归因时会对照同题其他 Agent 的 Trace，每个 Agent 取一条，优先取通过的。'),
      h('p', 'muted', '通过、明确环境故障、待复核及已有归因不重复调用模型归因。'),
      h('label', 'discover', checkbox, discoverText),
      hint,
      error,
      div(
        'flex',
        button('btn', () => modal.close(), '取消'),
        launch,
      ),
    ),
    true,
  );
}
const recheckTones = {
  all_pass: 'pass',
  some_pass: 'review',
  fail_same: 'model',
  fail_overlap: 'model',
  fail_different: 'harness',
  fail_new: 'harness',
};
function recheckSide(result, entry, name) {
  const side = entry[name];
  const parts = [
    ...Object.entries(side.codes).map(([code, n]) => code + '×' + n),
    ...Object.entries(side.uncoded).map(([kind, n]) => result.uncoded[kind] + '×' + n),
  ];
  const extra = [side.running && '运行中 ' + side.running, side.unscored.length && '无效 ' + side.unscored.length]
    .filter(Boolean)
    .join(' · ');
  const trials = [...side.failures, ...side.unscored].map((f) => {
    const mark = f.code || result.uncoded[f.kind];
    const who = f.source === 'manual' ? '人工' : f.kind === 'code' ? '未经人工确认' : '';
    const text = h('span', 'break', f.rationale || f.brief);
    return div(
      'stack',
      div(
        'flex wrap',
        link('/#/job/' + encodeURIComponent(side.job) + '/' + encodeURIComponent(f.trial), f.trial),
        h('span', 'tag', mark),
        small([who, side.unscored.includes(f) && f.status + '，不计入比较'].filter(Boolean).join(' · ')),
      ),
      (f.rationale || f.brief) && text,
    );
  });
  const outcome = side.attempts ? [bold(side.passes + '/' + side.attempts), ' 通过 · ', parts.join('、') || '无失败'] : ['无有效尝试'];
  if (!trials.length) return h('td', '', outcome, extra && small(' ' + extra));
  return h('td', '', h('details', '', h('summary', '', outcome, extra && small(' ' + extra)), trials));
}
function recheckTable(result) {
  const head = h('tr', '', ...['状态', '题目', '基线（通过/有效尝试 · 失败归因）', '重跑（通过/有效尝试 · 失败归因）'].map((t) => h('th', '', t)));
  const body = result.tasks.map((entry) =>
    h(
      'tr',
      '',
      h('td', '', color(h('span', 'tag', result.statuses[entry.status]), recheckTones[entry.status] || 'wait')),
      h('td', 'name break', entry.task),
      recheckSide(result, entry, 'baseline'),
      recheckSide(result, entry, 'rerun'),
    ),
  );
  return h('table', 'matrix recheck', h('thead', '', head), h('tbody', '', body));
}
async function recheck(rerun = '', baseline = '') {
  const jobInput = h('input', '');
  const baseInput = h('input', '');
  jobInput.placeholder = '重跑作业，如 bench-…';
  baseInput.placeholder = '基线作业；作业记录了基线时可留空';
  jobInput.value = rerun;
  baseInput.value = baseline;
  const out = div('stack');
  let harness = board.refresh?.harness || 'claude';
  const known = h('select', '');
  known.setAttribute('aria-label', '已有的重跑复核');
  known.add(new Option('选择已记录的重跑…', ''));
  known.onchange = () => {
    if (!known.value) return;
    [jobInput.value, baseInput.value] = JSON.parse(known.value);
    show();
  };
  async function show() {
    if (!jobInput.value.trim()) return;
    out.replaceChildren(small('正在比较…'));
    try {
      const params = new URLSearchParams({ job: jobInput.value.trim() });
      if (baseInput.value.trim()) params.set('baseline', baseInput.value.trim());
      const result = await api('/api/fa/recheck?' + params);
      baseInput.value = result.baseline;
      const waiting = result.unanalysed;
      const error = small('');
      const fill = h('input', '');
      fill.type = 'checkbox';
      const go = button('btn primary', async () => {
        go.disabled = true;
        error.textContent = '正在检查分析引擎是否已登录…';
        try {
          board.refresh = await api('/api/fa/recheck', {
            job: result.rerun,
            baseline: result.baseline,
            harness,
            fill_baseline: fill.checked,
          });
          modal.close();
          render();
          monitor();
        } catch (e) {
          error.textContent = e.message;
          go.disabled = false;
        }
      });
      const describe = () => {
        const n = waiting.rerun + (fill.checked ? waiting.baseline : 0);
        go.textContent = '归因 ' + n + ' 条未归因的失败';
        go.disabled = !n || board.refresh?.running;
      };
      fill.onchange = describe;
      describe();
      out.replaceChildren(
        div('note', result.note),
        div(
          'flex wrap',
          Object.entries(result.summary).map(([status, n]) =>
            color(h('span', 'tag', result.statuses[status] + ' ' + n + ' 题'), recheckTones[status] || 'wait'),
          ),
        ),
        recheckTable(result),
        board.can_edit &&
          (waiting.rerun || waiting.baseline) > 0 &&
          div(
            'stack',
            div('note', '重跑有 ' + waiting.rerun + ' 条、基线有 ' + waiting.baseline + ' 条失败还没有归因。归因会消耗工作台上分析引擎的订阅额度，对照的同题 Trace 沿用基线归因时的那几条。'),
            waiting.baseline > 0 && h('label', 'discover', fill, '同时归因基线的 ' + waiting.baseline + ' 条'),
            div('flex wrap', menu('分析引擎', harnesses, harness, (id) => (harness = id)), go),
            error,
          ),
      );
    } catch (e) {
      out.replaceChildren(div('pending', e.message));
    }
  }
  popup(
    '重跑复核 · 与基线逐题对比',
    div('pad stack', div('flex wrap recheckform', known, jobInput, baseInput, button('btn', show, '比较')), out),
  );
  show();
  try {
    const { rechecks } = await api('/api/fa/rechecks');
    for (const r of rechecks) known.add(new Option(r.rerun + ' ← ' + r.baseline, JSON.stringify([r.rerun, r.baseline])));
    known.hidden = !rechecks.length;
  } catch (e) {
    known.hidden = true;
  }
}
function header() {
  const logo = link('/', h('span', 'symbol'), 'AutoFA', h('span', '', 'Bench'));
  logo.className = 'brand';
  logo.title = '返回 Bench';
  const tabs = ['题目分级', '全局矩阵', '差异分析', '步骤对照'].map((t, i) =>
    button(
      view === i ? 'active' : '',
      () => {
        view = i;
        criteria = {};
        axis = 'tasks';
        render();
      },
      icon(['grade', 'scope', 'duel', 'steps'][i]),
      t,
    ),
  );
  const theme = button(
    'quiet',
    () => {
      const light = document.body.classList.toggle('light');
      localStorage.setItem('fa-theme', light ? 'light' : 'dark');
      render();
    },
    icon(document.body.classList.contains('light') ? 'moon' : 'theme'),
  );
  theme.setAttribute('aria-label', '切换深浅主题');
  return h(
    'header',
    '',
    h(
      'nav',
      'shell',
      logo,
      div('views', tabs),
      div(
        'utilities',
        link('/#/fa', '分析记录'),
        button('quiet', () => recheck(), icon('duel'), '重跑复核'),
        button('quiet', () => load(), icon('reset'), '刷新'),
        theme,
      ),
    ),
  );
}
function heading() {
  const ready = board.sources.filter((x) => x.complete).length;
  const suites = [...new Map(board.options.map((o) => [o.suite, o.label]))];
  const models = board.options.filter((o) => o.suite === board.suite).map((o) => [o.model, o.model]);
  function open(suite, model) {
    const available = board.options.filter((o) => o.suite === suite);
    const target = available.find((o) => o.model === model) || available[0];
    history.replaceState(null, '', '/autofa?' + new URLSearchParams({ suite, model: target.model }));
    criteria = {};
    selected = other = null;
    load();
  }
  const total = Object.keys(board.grades).length;
  const missing = Object.keys(board.incomplete).length;
  const sources = div(
    'context',
    menu('评测集', suites, board.suite, (suite) => open(suite, board.model)),
    menu('模型', models, board.model, (model) => open(board.suite, model)),
    h('span', '', (scoped() ? gradedTasks().length + ' / ' : '') + total + ' 道共同题目 · ' + traces.length + ' 条 Trace'),
    missing > 0 && button('link', showIncomplete, '另有 ' + missing + ' 题未跑齐'),
  );
  const busy = board.refresh.running;
  const go = button('btn primary', start, icon('play'), busy ? '分析中…' : '开始分析');
  const idle = !count('wait') && !canDiscover(traces);
  go.disabled = busy || Boolean(board.blocked) || idle;
  go.title = board.blocked || (idle ? '当前范围没有待分析记录' : '分析当前范围：' + scopeText());
  const rules = traces.filter((r) => r.source === 'rule').length;
  const waiting = unreviewed().length;
  const review = button(
    'btn',
    () => {
      view = 3;
      selected = other = null;
      filter({ unreviewed: true });
    },
    '待人工确认',
    h('em', '', waiting),
  );
  review.disabled = !waiting;
  return div(
    'heading between',
    div(
      '',
      div(
        'flex wrap',
        h('h1', '', ['题目分级', '评测总览', '同题差异', 'Trace 对照'][view]),
        h('span', 'live', ready + ' / 4 个 Agent 已跑完'),
      ),
      sources,
    ),
    div('run', small('规则已识别 ' + rules + ' 条环境故障'), review, go),
  );
}
function progressText(info) {
  const done = info.total > 0 && '已完成 ' + info.results.length + '/' + info.total + ' 条归因';
  return [info.stage, done, info.suite, info.model].filter(Boolean).join(' · ');
}
function resultFeed(info) {
  if (!info.results?.length) return null;
  const byKey = new Map(traces.map((r) => [r.key, r]));
  const found = info.results.map((x) => byKey.get(JSON.stringify([x.job, x.trial]))).filter((r) => r?.finding);
  if (!found.length) return null;
  const feed = h(
    'details',
    'panel feed',
    h('summary', '', '本次归因结果 · ' + found.length + ' 条，最新的在最前'),
    div(
      'feedlist',
      found
        .reverse()
        .map((r) =>
          button('lineitem', () => detail(r), tag(cat(r), label(r)), h('span', 'grow break', title(r)), small(names[r.a])),
        ),
    ),
  );
  feed.open = feedOpen ?? info.running;
  feed.ontoggle = () => (feedOpen = feed.open);
  return feed;
}
function render() {
  document.body.classList.remove('m0', 'm1', 'm2', 'm3');
  document.body.classList.add('m' + view);
  if (!board?.options?.length) {
    app.replaceChildren(
      header(),
      h('main', 'shell empty', '暂无已同步的 Profile 评测。请先在 Bench 运行评测。', link('/#/fa', '查看已有分析记录')),
    );
    return;
  }
  const info = board.refresh;
  const banner = info.running
    ? progressText(info)
    : info.suite === board.suite && info.model === board.model && info.error
      ? info.error + ' · ' + info.id
      : board.blocked;
  const profiles = h(
    'details',
    'sources',
    h('summary', '', '选择 Profile · 默认取覆盖题目最多的配置，按题目取权威或最新结果'),
    board.sources.map((s) => {
      const name = names[agents.indexOf(s.agent)];
      const choices = s.options.map((p) => [p.id, p.name + ' · ' + p.tasks + ' 题']);
      return div(
        'flex wrap',
        link('/#/profile/' + encodeURIComponent(s.profile), name, icon('arrow')),
        menu(name + ' Profile', choices, s.profile, (id) => {
          const params = new URLSearchParams({
            suite: board.suite,
            model: board.model,
            ...profileIds(),
            [s.agent]: id,
          });
          history.replaceState(null, '', '/autofa?' + params);
          criteria = {};
          selected = other = null;
          load();
        }),
      );
    }),
  );
  app.replaceChildren(
    header(),
    h(
      'main',
      'shell',
      heading(),
      banner && div('pending', banner),
      resultFeed(info),
      profiles,
      view > 0 && scopeStrip(),
      board.trials.length
        ? [grading, overview, contrast, inspector][view]()
        : div('empty', '还没有四个 Agent 都跑出有效结果的题目'),
    ),
  );
}
function monitor() {
  clearTimeout(poll);
  if (!board.refresh?.running) return;
  poll = setTimeout(async () => {
    try {
      const state = await api('/api/fa/status');
      if (!state.running) {
        await load();
        notify(state.error || '分析完成');
        return;
      }
      const advanced = state.results.length !== board.refresh.results.length || state.stage !== board.refresh.stage;
      if (advanced && document.activeElement?.tagName !== 'SELECT') await showNewResults();
      else document.querySelector('.pending').textContent = progressText(state);
    } catch (e) {
      notify(e.message);
    }
    monitor();
  }, 5000);
}
async function showNewResults() {
  const seq = loading;
  const result = await api('/api/fa/matrix' + location.search);
  if (seq !== loading) return;
  const scrolled = ['.feedlist', '.work'].map((area) => [area, document.querySelector(area)?.scrollTop]);
  const sourcesOpen = document.querySelector('.sources')?.open;
  board = result;
  prepare();
  render();
  for (const [area, top] of scrolled) document.querySelector(area)?.scrollTo(0, top || 0);
  document.querySelector('.sources').open = sourcesOpen;
}
async function load() {
  const seq = ++loading;
  clearTimeout(poll);
  app.replaceChildren(h('main', 'shell empty', '正在读取评测结果…'));
  try {
    const result = await api('/api/fa/matrix' + location.search);
    if (seq !== loading) return;
    board = result;
    if (board.options.length) prepare();
    render();
    monitor();
  } catch (e) {
    if (seq !== loading) return;
    app.replaceChildren(
      h('main', 'shell empty stack', e.message, link('/autofa', '重新载入'), link('/', '返回 Bench')),
    );
  }
}
document.body.classList.toggle('light', localStorage.getItem('fa-theme') === 'light');
addEventListener('focus', () => showContinued().catch((e) => notify(e.message)));
load();
