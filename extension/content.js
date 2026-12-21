// Shows the agent cursor as the tab icon on tabs the /tab agent is driving.
// Deliberately exposes nothing to the page: no message listener, no globals.
(() => {
  const CURSOR_ICON = 'data:image/svg+xml,' + encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">' +
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">' +
    '<stop offset="0" stop-color="#5B8CFF"/><stop offset="1" stop-color="#8B5CF6"/></linearGradient></defs>' +
    '<circle cx="16" cy="16" r="15" fill="#6D8BFF" opacity=".22"/>' +
    '<path d="M8 4 L8 26 L13.6 20.4 L17.6 29 L21.4 27.3 L17.5 18.8 L25.2 18.8 Z" ' +
    'fill="url(#g)" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg>');

  let observer = null;
  let removed = [];

  function applyMarker() {
    const head = document.head || document.documentElement;
    if (!head) return;
    for (const l of document.querySelectorAll('link[rel~="icon"]:not([data-claude-agent])')) {
      removed.push(l);
      l.remove();
    }
    let link = document.querySelector('link[data-claude-agent]');
    if (!link) {
      link = document.createElement('link');
      link.rel = 'icon';
      link.type = 'image/svg+xml';
      link.dataset.claudeAgent = '1';
    }
    link.href = CURSOR_ICON;
    if (link.parentNode !== head) head.appendChild(link);
  }

  function mark() {
    if (observer) return;
    const go = () => {
      applyMarker();
      // Sites like Gmail swap their favicon (unread counts); put ours back.
      observer = new MutationObserver(() => {
        if (!document.querySelector('link[data-claude-agent]') ||
            document.querySelector('link[rel~="icon"]:not([data-claude-agent])')) applyMarker();
      });
      observer.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['href', 'rel'] });
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go, { once: true });
    else go();
  }

  function unmark() {
    if (observer) observer.disconnect();
    observer = null;
    const ours = document.querySelector('link[data-claude-agent]');
    if (ours) ours.remove();
    const head = document.head || document.documentElement;
    for (const l of removed) head.appendChild(l);
    removed = [];
  }

  chrome.runtime.sendMessage({ op: 'isAgent' }).then((r) => { if (r && r.agent) mark(); }).catch(() => {});
  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.op === 'mark') mark();
    if (msg && msg.op === 'unmark') unmark();
  });
})();
