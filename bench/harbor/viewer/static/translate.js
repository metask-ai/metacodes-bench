'use strict';
{
  const PREFERENCE = 'bench-translate';
  const MAX_CHARACTERS = 8000;
  const MAX_REQUESTS = 3;
  const ENGLISH_PROSE = /[A-Za-z]{2,}[ ,.:;]+[A-Za-z]{2,}/;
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
      const { text, resolve, reject } = waiting.pop();
      running += 1;
      send(text)
        .then(resolve, reject)
        .finally(() => {
          running -= 1;
          runNext();
        });
    }
  }

  async function send(text) {
    const response = await fetch('/api/fa/translate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || '翻译失败');
    return body.translation;
  }

  function request(text) {
    if (!requests.has(text)) {
      const result = new Promise((resolve, reject) => waiting.push({ text, resolve, reject }));
      requests.set(text, result);
      result.catch(() => requests.delete(text));
      runNext();
    }
    return requests.get(text);
  }

  async function showChinese(element) {
    const text = originals.get(element);
    if (['pending', 'done'].includes(element.dataset.translate)) return;
    if (text.length > MAX_CHARACTERS) {
      element.dataset.translate = 'long';
      return;
    }
    element.dataset.translate = 'pending';
    try {
      const chinese = await request(text);
      if (!enabled) return;
      element.textContent = chinese;
      element.dataset.translate = 'done';
    } catch (error) {
      if (!enabled) return;
      element.dataset.translate = 'failed';
      element.title = error.message;
    }
  }

  function showOriginal(element) {
    if (!originals.has(element)) return;
    element.textContent = originals.get(element);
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
      if (!ENGLISH_PROSE.test(element.textContent)) return;
      originals.set(element, element.textContent);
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
