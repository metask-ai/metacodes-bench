'use strict';
{
  const PREFERENCE = 'bench-translate';
  const MAX_CHARACTERS = 8000;
  const MAX_REQUESTS = 3;
  const ENGLISH_PROSE = /[A-Za-z]{2,}[ ,.:;]+[A-Za-z]{2,}/;
  const FIELD_CHARACTERS = 2400;
  const originals = new WeakMap();
  const requests = new Map();
  const visible = new Set();
  const waiting = [];
  let running = 0;
  let enabled = localStorage.getItem(PREFERENCE) === 'on';

  const viewport = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      if (isIntersecting) {
        visible.add(target);
        if (enabled) showChinese(target);
      } else {
        visible.delete(target);
        if (!target.isConnected) viewport.unobserve(target);
      }
    }
  });

  function runNext() {
    while (running < MAX_REQUESTS && waiting.length) {
      const { text, style, resolve, reject } = waiting.pop();
      running += 1;
      send(text, style)
        .then(resolve, reject)
        .finally(() => {
          running -= 1;
          runNext();
        });
    }
  }

  function clip(text, limit) {
    if (text.length <= limit) return text;
    const half = Math.floor(limit / 2) - 20;
    return text.slice(0, half) + `\n[… ${text.length - 2 * half} characters omitted …]\n` + text.slice(-half);
  }

  function stepText(step) {
    const parts = [
      ['Message', step.message],
      ['Reasoning', step.reasoning],
      ...(step.tool_calls || []).map((call) => ['Tool call ' + call.name, call.arguments]),
      ...(step.observations || []).map((result) => [result.is_error ? 'Error result' : 'Result', result.content]),
    ];
    const text = parts
      .filter(([, content]) => content)
      .map(([name, content]) => name + ':\n' + clip(String(content), FIELD_CHARACTERS))
      .join('\n\n');
    return text && clip(`Step by ${step.source}\n\n${text}`, MAX_CHARACTERS);
  }

  async function send(text, style) {
    const response = await fetch('/api/fa/translate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, style }),
    });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || '翻译失败');
    return body.translation;
  }

  function request(text, style) {
    const key = style + text;
    if (!requests.has(key)) {
      const result = new Promise((resolve, reject) => waiting.push({ text, style, resolve, reject }));
      requests.set(key, result);
      result.catch(() => requests.delete(key));
      runNext();
    }
    return requests.get(key);
  }

  function summaryOf(chinese, nodes) {
    const summary = document.createElement('p');
    summary.className = 'step-summary';
    summary.textContent = chinese;
    const original = document.createElement('details');
    original.className = 'step-original';
    const heading = document.createElement('summary');
    heading.textContent = '原始内容';
    original.append(heading, ...nodes);
    return [summary, original];
  }

  async function showChinese(element) {
    const { text, style, nodes } = originals.get(element);
    if (['pending', 'done'].includes(element.dataset.translate)) return;
    if (text.length > MAX_CHARACTERS) {
      element.dataset.translate = 'long';
      return;
    }
    element.dataset.translate = 'pending';
    try {
      const chinese = await request(text, style);
      if (!enabled) return;
      element.replaceChildren(...(style === 'summary' ? summaryOf(chinese, nodes) : [chinese]));
      element.dataset.translate = 'done';
    } catch (error) {
      if (!enabled) return;
      element.dataset.translate = 'failed';
      element.title = error.message;
    }
  }

  function showOriginal(element) {
    if (!originals.has(element)) return;
    element.replaceChildren(...originals.get(element).nodes);
    element.dataset.translate = '';
    element.removeAttribute('title');
  }

  function label(button) {
    button.textContent = enabled ? '显示原文' : '翻译成中文';
    button.setAttribute('aria-pressed', String(enabled));
  }

  function toggle() {
    enabled = !enabled;
    localStorage.setItem(PREFERENCE, enabled ? 'on' : 'off');
    document.querySelectorAll('[data-translate-toggle]').forEach(label);
    if (enabled) {
      visible.forEach(showChinese);
    } else {
      waiting.splice(0).forEach(({ reject }) => reject(new Error('已切回原文')));
      document.querySelectorAll('[data-translate]').forEach(showOriginal);
    }
  }

  function addText(element) {
    if (!originals.has(element)) {
      const nodes = [...element.childNodes];
      const original = element.traceStep
        ? { text: stepText(element.traceStep), style: 'summary', nodes }
        : { text: ENGLISH_PROSE.test(element.textContent) && element.textContent, style: 'translation', nodes };
      if (!original.text) return;
      originals.set(element, original);
    }
    viewport.observe(element);
  }

  function addButton(button) {
    button.title = '用工作台上的 Claude Code 订阅翻译当前看到的内容，译文会保存';
    button.onclick = toggle;
    label(button);
  }

  function addWithin(root, selector, add) {
    if (root.matches(selector)) add(root);
    root.querySelectorAll(selector).forEach(add);
  }

  function addPart(root) {
    addWithin(root, '[data-translate]', addText);
    addWithin(root, '[data-translate-toggle]', addButton);
  }

  new MutationObserver((changes) => {
    for (const { addedNodes } of changes) {
      for (const node of addedNodes) if (node instanceof Element) addPart(node);
    }
  }).observe(document.body, { childList: true, subtree: true });
  addPart(document.body);
}
