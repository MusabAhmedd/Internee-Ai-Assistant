/*!
 * Internee.pk Intern Assistant - embeddable chat widget
 * -----------------------------------------------------
 * One script tag:
 *   <script src="https://<gateway-host>/chat-widget.js"
 *           data-api-base="https://<gateway-host>" data-title="Intern Assistant" defer></script>
 *
 * Optional attributes: data-subtitle, data-launcher-label
 *
 * Public API (used by the demo page):
 *   window.InterneeChat.open() / close() / toggle() / send(text) / destroy()
 *
 * Accessibility: launcher and send are real <button>s, messages live in an
 * aria-live=polite log, Escape closes the panel, every control has a label, focus rings
 * are visible and animation respects prefers-reduced-motion. Styles are injected inline
 * (no external CSS) so the widget also renders in sandboxed previews and offline demos.
 */
(function () {
  "use strict";

  var script = document.currentScript;
  var API_BASE = ((script && script.dataset.apiBase) || window.INTERNEE_API_BASE || "")
    .replace(/\/$/, "");
  var TITLE = (script && script.dataset.title) || "Intern Assistant";
  var SUBTITLE = (script && script.dataset.subtitle) || "Answers from the intern knowledge base";
  var LAUNCHER_LABEL = (script && script.dataset.launcherLabel) || "Ask the intern bot";
  var REQUEST_TIMEOUT_MS = 25000;

  if (window.InterneeChat) return; // already embedded

  // --- icons (Lucide-style, 24px grid, stroke-based) --------------------------
  var ICONS = {
    send: '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
    close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    minimize: '<path d="M5 12h14"/>',
    chat: '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
    sparkles: '<path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/>',
    up: '<path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z"/>',
    down: '<path d="M17 14V2"/><path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    calendar: '<path d="M8 2v4"/><path d="M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/>',
    upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/>',
    award: '<circle cx="12" cy="8" r="6"/><path d="M15.48 12.89 17 22l-5-3-5 3 1.52-9.11"/>',
    lifebuoy: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="4"/><path d="m4.93 4.93 4.24 4.24"/><path d="m14.83 9.17 4.24-4.24"/><path d="m14.83 14.83 4.24 4.24"/><path d="m9.17 14.83-4.24 4.24"/>',
    alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    retry: '<path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>',
    bookmark: '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/>'
  };

  function icon(name, size, cls) {
    return '<svg class="' + (cls || "") + '" width="' + (size || 18) + '" height="' + (size || 18) +
      '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
      'stroke-linejoin="round" aria-hidden="true" focusable="false">' + ICONS[name] + "</svg>";
  }

  // --- tiny DOM helpers -------------------------------------------------------
  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (key) {
      if (key === "text") node.textContent = attrs[key];
      else if (key === "html") node.innerHTML = attrs[key];
      else if (key === "className") node.className = attrs[key];
      else node.setAttribute(key, attrs[key]);
    });
    (children || []).forEach(function (child) { if (child) node.appendChild(child); });
    return node;
  }

  function newSessionId() {
    try {
      if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    } catch (e) { /* fall through */ }
    return "s-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
  }

  function getSessionId() {
    try {
      var existing = window.localStorage.getItem("internee_chat_session");
      if (existing) return existing;
      var created = newSessionId();
      window.localStorage.setItem("internee_chat_session", created);
      return created;
    } catch (e) {
      return newSessionId();
    }
  }

  var state = {
    open: false,
    busy: false,
    minimized: false,
    started: false,
    sessionId: getSessionId(),
    feedbackSent: {}
  };

  // --- styles -----------------------------------------------------------------
  // Tokens live on .internee-root so a host page can override them (e.g. --iw-brand).
  var css = [
    ".internee-root{",
    "--iw-ink:#0B1220;--iw-ink-2:#475569;--iw-ink-3:#8492A6;",
    "--iw-line:#E5EAF0;--iw-line-2:#D5DCE5;--iw-bg:#F6F8FA;--iw-surface:#fff;",
    "--iw-brand:#0F766E;--iw-brand-2:#14B8A6;--iw-brand-soft:#E6F6F3;--iw-brand-ink:#0B5D56;",
    "--iw-warn:#92400E;--iw-warn-bg:#FEF3C7;--iw-warn-line:#F5D88A;",
    "--iw-danger:#B91C1C;--iw-danger-bg:#FEF2F2;--iw-danger-line:#FECACA;",
    "--iw-ease:cubic-bezier(.22,1,.36,1);",
    "position:fixed;right:0;bottom:0;z-index:2147483647;font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;",
    "-webkit-font-smoothing:antialiased;line-height:1.5;color:var(--iw-ink)}",
    ":where(.internee-root) *{box-sizing:border-box}",
    ":where(.internee-root) button{font-family:inherit;cursor:pointer;border:0;background:none;color:inherit;padding:0;margin:0}",
    ":where(.internee-root) :is(h2,h3,p){margin:0}",
    ".internee-root svg{flex-shrink:0;display:block}",
    ".internee-root [hidden]{display:none!important}",
    ".internee-root :focus-visible{outline:2px solid var(--iw-brand-2);outline-offset:2px}",
    ".iw-sr{position:absolute!important;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}",

    // launcher
    ".iw-launcher{position:fixed;right:24px;bottom:24px;display:flex;align-items:center;gap:10px;height:52px;padding:0 20px 0 16px;border-radius:999px;",
    "background:var(--iw-ink);color:#fff;font-size:14px;font-weight:600;letter-spacing:-.005em;",
    "box-shadow:0 1px 0 rgba(255,255,255,.12) inset,0 12px 32px -8px rgba(11,18,32,.45),0 2px 6px rgba(11,18,32,.2);",
    "transition:transform .25s var(--iw-ease),box-shadow .25s var(--iw-ease),opacity .2s}",
    ".iw-launcher:hover{transform:translateY(-2px);box-shadow:0 1px 0 rgba(255,255,255,.12) inset,0 18px 36px -8px rgba(11,18,32,.5),0 2px 6px rgba(11,18,32,.2)}",
    ".iw-launcher:active{transform:translateY(0) scale(.98)}",
    ".iw-launcher-ic{position:relative;width:28px;height:28px;border-radius:50%;display:grid;place-items:center;background:linear-gradient(135deg,var(--iw-brand-2),var(--iw-brand))}",
    ".iw-launcher-ic::after{content:'';position:absolute;top:-1px;right:-1px;width:9px;height:9px;border-radius:50%;background:#4ADE80;border:2px solid var(--iw-ink)}",
    ".iw-launcher.is-open{opacity:0;pointer-events:none;transform:translateY(8px)}",

    // panel
    ".iw-panel{position:fixed;right:24px;bottom:24px;width:min(408px,calc(100vw - 32px));height:min(680px,calc(100vh - 48px));height:min(680px,calc(100dvh - 48px));",
    "display:flex;flex-direction:column;background:var(--iw-surface);border:1px solid var(--iw-line);border-radius:20px;overflow:hidden;",
    "box-shadow:0 40px 80px -20px rgba(11,18,32,.35),0 12px 28px -8px rgba(11,18,32,.18),0 0 0 1px rgba(11,18,32,.02);",
    "transform-origin:bottom right;transform:translateY(12px) scale(.96);opacity:0;pointer-events:none;",
    "transition:transform .3s var(--iw-ease),opacity .2s ease,height .3s var(--iw-ease)}",
    ".iw-panel.open{transform:none;opacity:1;pointer-events:auto}",
    ".iw-panel.minimized{height:72px}",
    ".iw-panel.minimized .iw-log,.iw-panel.minimized .iw-quick,.iw-panel.minimized .iw-form,.iw-panel.minimized .iw-foot{display:none}",
    ".iw-panel.minimized .iw-head{cursor:pointer}",

    // header
    ".iw-head{position:relative;display:flex;align-items:center;gap:12px;padding:16px 14px 16px 18px;color:#fff;flex-shrink:0;",
    "background:radial-gradient(120% 140% at 0% 0%,#14B8A6 0%,transparent 55%),linear-gradient(135deg,#0B1220 0%,#0E2F36 100%)}",
    ".iw-avatar{position:relative;width:40px;height:40px;border-radius:12px;display:grid;place-items:center;flex-shrink:0;",
    "background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.22);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px)}",
    ".iw-avatar::after{content:'';position:absolute;right:-3px;bottom:-3px;width:11px;height:11px;border-radius:50%;background:#4ADE80;border:2px solid #0E2F36}",
    ".iw-head-info{flex:1;min-width:0}",
    ".iw-title{margin:0;font-size:15px;font-weight:650;letter-spacing:-.01em;line-height:1.25}",
    ".iw-sub{margin:2px 0 0;font-size:12px;color:rgba(255,255,255,.72);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}",
    ".iw-head-actions{display:flex;gap:2px}",
    ".iw-icon-btn{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;color:rgba(255,255,255,.8);transition:background .15s,color .15s}",
    ".iw-icon-btn:hover{background:rgba(255,255,255,.14);color:#fff}",

    // log
    ".iw-log{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:20px 18px 8px;display:flex;flex-direction:column;gap:18px;background:var(--iw-bg);scroll-behavior:smooth}",
    ".iw-log::-webkit-scrollbar{width:8px}.iw-log::-webkit-scrollbar-thumb{background:var(--iw-line-2);border-radius:8px;border:2px solid var(--iw-bg)}",

    // welcome
    ".iw-welcome{margin:auto 0;display:flex;flex-direction:column;align-items:stretch;animation:iw-rise .5s var(--iw-ease) both}",
    ".iw-welcome-mark{width:48px;height:48px;border-radius:14px;display:grid;place-items:center;color:var(--iw-brand);background:var(--iw-brand-soft);border:1px solid #CBEBE5;margin-bottom:16px}",
    ".iw-welcome h3{margin:0;font-size:22px;line-height:1.2;letter-spacing:-.025em;font-weight:700}",
    ".iw-welcome p{margin:8px 0 18px;font-size:14px;color:var(--iw-ink-2);line-height:1.55}",
    ".iw-suggest{display:grid;grid-template-columns:1fr 1fr;gap:8px}",
    ".iw-suggest-btn{display:flex;flex-direction:column;align-items:flex-start;gap:10px;text-align:left;padding:12px;border-radius:14px;background:var(--iw-surface);border:1px solid var(--iw-line);",
    "font-size:13px;font-weight:550;line-height:1.3;color:var(--iw-ink);transition:border-color .15s,transform .2s var(--iw-ease),box-shadow .2s}",
    ".iw-suggest-btn .ic{width:28px;height:28px;border-radius:8px;display:grid;place-items:center;background:var(--iw-brand-soft);color:var(--iw-brand)}",
    ".iw-suggest-btn:hover{border-color:var(--iw-brand-2);transform:translateY(-2px);box-shadow:0 10px 20px -10px rgba(15,118,110,.35)}",
    ".iw-suggest-btn.human .ic{background:#EEF1F5;color:var(--iw-ink-2)}",

    // messages
    ".iw-row{display:flex;gap:10px;align-items:flex-end;animation:iw-rise .35s var(--iw-ease) both}",
    ".iw-row.user{justify-content:flex-end}",
    ".iw-row-avatar{width:28px;height:28px;border-radius:9px;display:grid;place-items:center;flex-shrink:0;color:#fff;background:linear-gradient(135deg,var(--iw-brand-2),var(--iw-brand));align-self:flex-start;margin-top:2px}",
    ".iw-stack{display:flex;flex-direction:column;align-items:flex-start;gap:8px;min-width:0;max-width:calc(100% - 38px)}",
    ".iw-row.user .iw-stack{align-items:flex-end;max-width:86%}",
    ".iw-bubble{padding:11px 14px;font-size:14px;line-height:1.6;word-wrap:break-word;overflow-wrap:anywhere;border-radius:18px}",
    ".iw-bubble.bot{background:var(--iw-surface);border:1px solid var(--iw-line);border-top-left-radius:6px;box-shadow:0 1px 2px rgba(11,18,32,.04)}",
    ".iw-bubble.user{background:linear-gradient(135deg,#0F766E,#0B5D56);color:#fff;border-bottom-right-radius:6px;box-shadow:0 6px 14px -6px rgba(15,118,110,.55);white-space:pre-wrap}",
    ".iw-bubble p{margin:0 0 8px}.iw-bubble p:last-child{margin-bottom:0}",
    ".iw-bubble ul,.iw-bubble ol{margin:6px 0 8px;padding-left:20px}.iw-bubble li{margin:3px 0}.iw-bubble li::marker{color:var(--iw-brand)}",
    ".iw-bubble strong{font-weight:650}",
    ".iw-bubble code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;background:#EEF2F6;border-radius:6px;padding:1px 6px}",
    ".iw-bubble a{color:var(--iw-brand);text-decoration:underline;text-underline-offset:2px}",

    // meta chips
    ".iw-meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px}",
    ".iw-chip{display:inline-flex;align-items:center;gap:5px;height:22px;padding:0 9px;border-radius:999px;font-size:11px;font-weight:600;letter-spacing:.01em;border:1px solid var(--iw-line);background:var(--iw-surface);color:var(--iw-ink-2)}",
    ".iw-chip.grounded{background:var(--iw-brand-soft);border-color:#CBEBE5;color:var(--iw-brand-ink)}",
    ".iw-chip.curated{background:#EEF2FF;border-color:#D9E0FF;color:#3730A3}",
    ".iw-chip.escalated{background:var(--iw-warn-bg);border-color:var(--iw-warn-line);color:var(--iw-warn)}",
    ".iw-chip.sample{background:#FFF7E0;border-color:var(--iw-warn-line);color:var(--iw-warn);text-transform:uppercase;letter-spacing:.06em;font-size:10px;font-weight:700}",
    ".iw-conf{display:inline-flex;align-items:center;gap:6px;font-size:11px;color:var(--iw-ink-3);font-weight:500}",
    ".iw-conf-bar{width:34px;height:4px;border-radius:4px;background:var(--iw-line);overflow:hidden}",
    ".iw-conf-bar i{display:block;height:100%;background:var(--iw-brand-2);border-radius:4px}",

    // sources
    ".iw-sources{width:100%;display:flex;flex-direction:column;gap:6px}",
    ".iw-sources-label{display:flex;align-items:center;gap:6px;font-size:11px;font-weight:650;text-transform:uppercase;letter-spacing:.07em;color:var(--iw-ink-3)}",
    ".iw-source{display:flex;align-items:center;gap:9px;padding:8px 10px;border-radius:11px;background:var(--iw-surface);border:1px solid var(--iw-line);font-size:12px;min-width:0}",
    ".iw-source .ic{color:var(--iw-brand);flex-shrink:0}",
    ".iw-source b{font-weight:600;color:var(--iw-ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}",
    ".iw-source span{color:var(--iw-ink-3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}",
    ".iw-source .sep{color:var(--iw-line-2);flex-shrink:0}",

    // feedback
    ".iw-feedback{display:flex;align-items:center;gap:4px;margin-top:-2px}",
    ".iw-thumb{width:30px;height:30px;border-radius:9px;display:grid;place-items:center;color:var(--iw-ink-3);transition:background .15s,color .15s,transform .15s}",
    ".iw-thumb:hover:not(:disabled){background:#E9EEF3;color:var(--iw-ink)}",
    ".iw-thumb[aria-pressed=true]{background:var(--iw-brand);color:#fff}",
    ".iw-thumb:disabled{cursor:default}.iw-thumb:disabled:not([aria-pressed=true]){opacity:.35}",
    ".iw-fb-sent{display:inline-flex;align-items:center;gap:5px;font-size:11.5px;font-weight:600;color:var(--iw-brand-ink);margin-left:6px;animation:iw-rise .3s var(--iw-ease) both}",

    // system / error
    ".iw-system{align-self:center;font-size:12px;color:var(--iw-ink-3);padding:4px 12px;background:#EDF1F5;border-radius:999px}",
    ".iw-error{display:flex;gap:10px;align-items:flex-start;padding:12px 14px;border-radius:14px;background:var(--iw-danger-bg);border:1px solid var(--iw-danger-line);color:var(--iw-danger);font-size:13px;line-height:1.5;animation:iw-rise .3s var(--iw-ease) both}",
    ".iw-error .txt{flex:1;min-width:0}",
    ".iw-retry{display:inline-flex;align-items:center;gap:6px;margin-top:8px;height:28px;padding:0 11px;border-radius:8px;background:#fff;border:1px solid var(--iw-danger-line);font-size:12px;font-weight:600;color:var(--iw-danger)}",
    ".iw-retry:hover{background:#FFF5F5}",

    // typing
    ".iw-typing{display:flex;align-items:center;gap:10px;animation:iw-rise .3s var(--iw-ease) both}",
    ".iw-typing-bubble{display:inline-flex;align-items:center;gap:5px;height:40px;padding:0 16px;border-radius:18px;border-top-left-radius:6px;background:var(--iw-surface);border:1px solid var(--iw-line)}",
    ".iw-dot{width:7px;height:7px;border-radius:50%;background:var(--iw-brand-2);animation:iw-bounce 1.2s infinite ease-in-out both}",
    ".iw-dot:nth-child(2){animation-delay:.15s}.iw-dot:nth-child(3){animation-delay:.3s}",
    ".iw-typing-text{font-size:12px;color:var(--iw-ink-3)}",

    // quick replies
    ".iw-quick{display:flex;gap:8px;padding:10px 18px 12px;overflow-x:auto;background:var(--iw-bg);flex-shrink:0;scrollbar-width:none;mask-image:linear-gradient(90deg,#000 calc(100% - 28px),transparent);-webkit-mask-image:linear-gradient(90deg,#000 calc(100% - 28px),transparent)}",
    ".iw-quick::-webkit-scrollbar{display:none}.iw-quick:empty{display:none}",
    ".iw-quick-btn{flex-shrink:0;height:32px;padding:0 14px;border-radius:999px;background:var(--iw-surface);border:1px solid var(--iw-line-2);font-size:12.5px;font-weight:550;color:var(--iw-ink-2);white-space:nowrap;transition:all .15s}",
    ".iw-quick-btn:hover{border-color:var(--iw-brand);color:var(--iw-brand-ink);background:var(--iw-brand-soft)}",

    // composer
    ".iw-form{display:flex;align-items:flex-end;gap:8px;padding:12px 14px 10px;background:var(--iw-surface);border-top:1px solid var(--iw-line);flex-shrink:0}",
    ".iw-field{flex:1;display:flex;align-items:flex-end;border-radius:16px;background:var(--iw-bg);border:1px solid var(--iw-line);transition:border-color .15s,box-shadow .15s,background .15s}",
    ".iw-field:focus-within{background:#fff;border-color:var(--iw-brand);box-shadow:0 0 0 4px rgba(20,184,166,.16)}",
    ".iw-input{flex:1;resize:none;border:0;outline:0;background:transparent;font:inherit;font-size:14px;line-height:20px;color:var(--iw-ink);padding:10px 14px;max-height:112px;min-height:40px}",
    ".internee-root .iw-input:focus-visible{outline:0}",
    ".iw-input::placeholder{color:var(--iw-ink-3)}",
    ".iw-input:disabled{opacity:.6}",
    ".iw-send{width:40px;height:40px;border-radius:13px;display:grid;place-items:center;color:#fff;flex-shrink:0;background:linear-gradient(135deg,#0F766E,#0B5D56);box-shadow:0 8px 16px -8px rgba(15,118,110,.7);transition:transform .2s var(--iw-ease),opacity .2s,box-shadow .2s}",
    ".iw-send:hover:not(:disabled){transform:translateY(-1px);box-shadow:0 12px 20px -8px rgba(15,118,110,.7)}",
    ".iw-send:disabled{opacity:.35;cursor:not-allowed;box-shadow:none}",
    ".iw-foot{padding:0 18px 12px;background:var(--iw-surface);font-size:11px;color:var(--iw-ink-3);text-align:center;flex-shrink:0}",

    "@keyframes iw-rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}",
    "@keyframes iw-bounce{0%,80%,100%{transform:translateY(0);opacity:.45}40%{transform:translateY(-4px);opacity:1}}",

    // mobile: full-screen sheet
    "@media (max-width:520px){",
    ".iw-launcher{right:16px;bottom:16px}",
    ".iw-launcher-label{display:none}.iw-launcher{padding:0 12px 0 12px}",
    ".iw-panel{right:0;bottom:0;left:0;width:100%;height:100vh;height:100dvh;border-radius:0;border:0}",
    ".iw-panel.minimized{height:72px}",
    ".iw-suggest-btn{padding:11px}",
    "}",
    "@media (prefers-reduced-motion:reduce){.internee-root *,.internee-root *::before,.internee-root *::after{animation:none!important;transition:none!important}.iw-log{scroll-behavior:auto}}"
  ].join("");

  // --- DOM --------------------------------------------------------------------
  var root = el("div", { className: "internee-root" });

  var launcher = el("button", {
    className: "iw-launcher",
    type: "button",
    "aria-expanded": "false",
    "aria-controls": "internee-panel",
    "aria-label": TITLE
  }, [
    el("span", { className: "iw-launcher-ic", html: icon("chat", 15) }),
    el("span", { className: "iw-launcher-label", text: LAUNCHER_LABEL })
  ]);

  var panel = el("section", {
    className: "iw-panel",
    id: "internee-panel",
    role: "dialog",
    "aria-label": TITLE + " chat",
    hidden: "hidden"
  });

  var minimizeBtn = el("button", { className: "iw-icon-btn", type: "button", "aria-label": "Minimize chat", title: "Minimize", html: icon("minimize") });
  var closeBtn = el("button", { className: "iw-icon-btn", type: "button", "aria-label": "Close chat", title: "Close", html: icon("close") });
  var head = el("header", { className: "iw-head" }, [
    el("div", { className: "iw-avatar", "aria-hidden": "true", html: icon("sparkles", 19) }),
    el("div", { className: "iw-head-info" }, [
      el("h2", { className: "iw-title", text: TITLE }),
      el("p", { className: "iw-sub", text: SUBTITLE })
    ]),
    el("div", { className: "iw-head-actions" }, [minimizeBtn, closeBtn])
  ]);

  var log = el("div", {
    className: "iw-log",
    role: "log",
    "aria-live": "polite",
    "aria-relevant": "additions",
    "aria-label": "Conversation"
  });
  var quick = el("div", { className: "iw-quick", role: "group", "aria-label": "Suggested questions" });
  var status = el("div", { className: "iw-sr", role: "status", "aria-live": "polite" });

  var input = el("textarea", {
    id: "internee-input",
    rows: "1",
    placeholder: "Ask about tasks, deadlines, certificates…",
    autocomplete: "off",
    maxlength: "1000",
    "aria-label": "Your question",
    className: "iw-input"
  });
  var send = el("button", { className: "iw-send", type: "submit", "aria-label": "Send message", title: "Send", html: icon("send", 18) });
  var form = el("form", { className: "iw-form" }, [el("div", { className: "iw-field" }, [input]), send]);
  var foot = el("div", { className: "iw-foot", text: "AI answers come from the knowledge base. Check important dates." });

  [head, log, quick, form, foot, status].forEach(function (n) { panel.appendChild(n); });

  root.appendChild(el("style", { text: css }));
  root.appendChild(panel);
  root.appendChild(launcher);
  document.body.appendChild(root);

  // --- rendering ------------------------------------------------------------
  function sourceKind(source) {
    if (source === "rag") return { cls: "grounded", label: "Grounded answer", ic: "shield" };
    if (source === "faq") return { cls: "curated", label: "Curated answer", ic: "check" };
    if (source === "fallback") return { cls: "escalated", label: "Escalated to support", ic: "lifebuoy" };
    return { cls: "", label: source || "Answer", ic: "check" };
  }

  function escapeHtml(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function inlineMd(escaped) {
    return escaped
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  }

  // Minimal, safe markdown: paragraphs, **bold**, `code`, links, "-" / "1." lists.
  function renderMarkdown(text) {
    var lines = escapeHtml(text).replace(/\r/g, "").split("\n");
    var out = [], list = null, para = [];
    function flushPara() { if (para.length) { out.push("<p>" + inlineMd(para.join("<br>")) + "</p>"); para = []; } }
    function flushList() { if (list) { out.push("<" + list.t + ">" + list.items.join("") + "</" + list.t + ">"); list = null; } }
    lines.forEach(function (line) {
      var ul = line.match(/^\s*[-*•]\s+(.*)/);
      var ol = line.match(/^\s*\d+[.)]\s+(.*)/);
      if (ul || ol) {
        flushPara();
        var t = ul ? "ul" : "ol";
        if (list && list.t !== t) flushList();
        if (!list) list = { t: t, items: [] };
        list.items.push("<li>" + inlineMd((ul || ol)[1]) + "</li>");
      } else if (!line.trim()) {
        flushPara(); flushList();
      } else {
        flushList(); para.push(line);
      }
    });
    flushPara(); flushList();
    return out.join("") || "<p></p>";
  }

  function botRow(stack) {
    return el("div", { className: "iw-row bot" }, [
      el("div", { className: "iw-row-avatar", "aria-hidden": "true", html: icon("sparkles", 14) }),
      stack
    ]);
  }

  function addUserMessage(text) {
    var row = el("div", { className: "iw-row user" }, [
      el("div", { className: "iw-stack" }, [el("div", { className: "iw-bubble user", text: text })])
    ]);
    log.appendChild(row);
    scrollToEnd();
  }

  function addBotMessage(payload) {
    var stack = el("div", { className: "iw-stack" });
    stack.appendChild(el("div", { className: "iw-bubble bot", html: renderMarkdown(payload.reply) }));

    // meta: answer type + confidence + SAMPLE disclosure (must stay visible)
    var kind = sourceKind(payload.source);
    var meta = el("div", { className: "iw-meta" });
    meta.appendChild(el("span", { className: "iw-chip " + kind.cls, html: icon(kind.ic, 12) + "<span>" + escapeHtml(kind.label) + "</span>" }));
    if (typeof payload.confidence === "number" && payload.source !== "faq") {
      var pct = Math.max(0, Math.min(100, Math.round(payload.confidence * 100)));
      meta.appendChild(el("span", {
        className: "iw-conf",
        title: "Retrieval confidence",
        html: '<span class="iw-conf-bar"><i style="width:' + pct + '%"></i></span>' + pct + "% match"
      }));
    }
    if (payload.sample_content) {
      meta.appendChild(el("span", { className: "iw-chip sample", text: "Sample data" }));
    }
    stack.appendChild(meta);

    // sources
    if (payload.citations && payload.citations.length) {
      var box = el("div", { className: "iw-sources" });
      box.appendChild(el("div", { className: "iw-sources-label", html: icon("bookmark", 12) + "<span>Sources</span>" }));
      payload.citations.forEach(function (c) {
        box.appendChild(el("div", { className: "iw-source", html:
          '<span class="ic">' + icon("file", 15) + "</span><b>" + escapeHtml(c.doc) + "</b>" +
          (c.section ? '<span class="sep">/</span><span>' + escapeHtml(c.section) + "</span>" : "")
        }));
      });
      stack.appendChild(box);
    }

    // feedback
    if (payload.message_id) {
      var fb = el("div", { className: "iw-feedback", role: "group", "aria-label": "Rate this answer" });
      [["up", "Helpful"], ["down", "Not helpful"]].forEach(function (pair) {
        var button = el("button", {
          className: "iw-thumb",
          type: "button",
          "data-rating": pair[0],
          "aria-pressed": state.feedbackSent[payload.message_id] === pair[0] ? "true" : "false",
          "aria-label": pair[1],
          title: pair[1],
          html: icon(pair[0], 15)
        });
        button.addEventListener("click", function () { sendFeedback(payload.message_id, pair[0], fb); });
        fb.appendChild(button);
      });
      fb.appendChild(el("span", { className: "iw-fb-sent", hidden: "hidden", html: icon("check", 13) + "<span>Thanks for the feedback</span>" }));
      stack.appendChild(fb);
    }

    log.appendChild(botRow(stack));
    scrollToEnd();
  }

  function addErrorMessage(message, retryText) {
    var txt = el("div", { className: "txt" }, [el("div", { text: message })]);
    if (retryText) {
      var retry = el("button", { className: "iw-retry", type: "button", html: icon("retry", 13) + "<span>Try again</span>" });
      txt.appendChild(retry);
      retry.addEventListener("click", function () {
        err.remove();
        sendMessage(retryText);
      });
    }
    var err = el("div", { className: "iw-error", role: "alert" }, [el("span", { html: icon("alert", 18) }), txt]);
    log.appendChild(err);
    scrollToEnd();
  }

  function showTyping(show) {
    var existing = log.querySelector(".iw-typing");
    if (show) {
      if (existing) return;
      log.appendChild(el("div", { className: "iw-typing" }, [
        el("div", { className: "iw-row-avatar", "aria-hidden": "true", html: icon("sparkles", 14) }),
        el("div", { className: "iw-typing-bubble", "aria-hidden": "true" }, [
          el("span", { className: "iw-dot" }), el("span", { className: "iw-dot" }), el("span", { className: "iw-dot" })
        ]),
        el("span", { className: "iw-typing-text", text: "Checking the knowledge base…" })
      ]));
      scrollToEnd();
    } else if (existing) {
      existing.remove();
    }
  }

  function setQuickReplies(buttons) {
    quick.textContent = "";
    (buttons || []).slice(0, 6).forEach(function (button) {
      var node = el("button", { type: "button", className: "iw-quick-btn", text: button.title });
      node.addEventListener("click", function () { sendMessage(button.payload || button.title); });
      quick.appendChild(node);
    });
  }

  var SUGGESTIONS = [
    { ic: "calendar", title: "When is the deadline?", payload: "When is the task deadline?" },
    { ic: "upload", title: "Submission format", payload: "What format should I submit in?" },
    { ic: "award", title: "How do I get my certificate?", payload: "How do I get my certificate?" },
    { ic: "lifebuoy", title: "Talk to a human", payload: "I want to talk to a human", human: true }
  ];

  function showWelcome() {
    log.textContent = "";
    var grid = el("div", { className: "iw-suggest" });
    SUGGESTIONS.forEach(function (s) {
      var b = el("button", {
        type: "button",
        className: "iw-suggest-btn" + (s.human ? " human" : ""),
        html: '<span class="ic">' + icon(s.ic, 16) + "</span><span>" + escapeHtml(s.title) + "</span>"
      });
      b.addEventListener("click", function () { sendMessage(s.payload); });
      grid.appendChild(b);
    });
    log.appendChild(el("div", { className: "iw-welcome", id: "iw-welcome" }, [
      el("div", { className: "iw-welcome-mark", html: icon("sparkles", 22) }),
      el("h3", { text: "Hi, I'm your intern assistant" }),
      el("p", { text: "Ask me about tasks, deadlines, submissions or certificates. Every answer cites the document it came from." }),
      grid
    ]));
    setQuickReplies([]);
  }

  function setBusy(busy) {
    state.busy = busy;
    send.disabled = busy;
    input.disabled = busy;
    status.textContent = busy ? "Looking that up in the knowledge base…" : "";
    showTyping(busy);
  }

  function scrollToEnd() { log.scrollTop = log.scrollHeight; }

  function autosize() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 112) + "px";
  }

  // --- networking ------------------------------------------------------------
  function apiFetch(path, body) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, REQUEST_TIMEOUT_MS);
    return fetch(API_BASE + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal
    }).then(function (response) {
      clearTimeout(timer);
      if (response.status === 204) return null;
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) {
          var detail = (data && (data.detail || data.error)) || ("HTTP " + response.status);
          var error = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
          error.status = response.status;
          throw error;
        }
        return data;
      });
    }, function (error) {
      clearTimeout(timer);
      throw error;
    });
  }

  function sendFeedback(messageId, rating, group) {
    apiFetch("/api/feedback", { message_id: messageId, rating: rating }).then(function () {
      state.feedbackSent[messageId] = rating;
      Array.prototype.forEach.call(group.querySelectorAll(".iw-thumb"), function (button) {
        button.setAttribute("aria-pressed", button.getAttribute("data-rating") === rating ? "true" : "false");
        button.disabled = true;
      });
      var sentEl = group.querySelector(".iw-fb-sent");
      if (sentEl) sentEl.hidden = false;
      status.textContent = "Thanks, your feedback was recorded.";
    }).catch(function () {
      status.textContent = "Could not save feedback. Please try again.";
    });
  }

  function sendMessage(text) {
    var value = (text || input.value || "").trim();
    if (!value || state.busy) return;
    if (value.length > 1000) value = value.slice(0, 1000);
    if (!state.started) { state.started = true; log.textContent = ""; }
    input.value = "";
    autosize();
    setQuickReplies([]);
    addUserMessage(value);
    setBusy(true);
    apiFetch("/api/chat", { session_id: state.sessionId, message: value }).then(function (payload) {
      setBusy(false);
      addBotMessage(payload || { reply: "" });
      setQuickReplies(payload && payload.buttons);
      input.focus();
    }).catch(function (error) {
      setBusy(false);
      if (error.status === 429) {
        addErrorMessage("You're sending messages too quickly. Please wait a few seconds and try again.", value);
      } else if (error.name === "AbortError") {
        addErrorMessage("The assistant took too long to respond. Please try again.", value);
      } else {
        addErrorMessage("I couldn't reach the assistant (" + error.message + ").", value);
      }
      input.focus();
    });
  }

  // --- interaction ----------------------------------------------------------
  var closeTimer = null;

  function open() {
    if (state.open) return;
    state.open = true;
    clearTimeout(closeTimer);
    if (state.minimized) minimize(false);
    panel.hidden = false;
    requestAnimationFrame(function () { requestAnimationFrame(function () { panel.classList.add("open"); }); });
    launcher.setAttribute("aria-expanded", "true");
    launcher.classList.add("is-open");
    if (!log.childNodes.length) showWelcome();
    setTimeout(function () { input.focus(); }, 60);
  }

  function close() {
    if (!state.open) return;
    state.open = false;
    panel.classList.remove("open");
    launcher.setAttribute("aria-expanded", "false");
    launcher.classList.remove("is-open");
    closeTimer = setTimeout(function () { if (!state.open) panel.hidden = true; }, 260);
    launcher.focus();
  }

  function toggle() { state.open ? close() : open(); }

  function minimize(force) {
    state.minimized = typeof force === "boolean" ? force : !state.minimized;
    panel.classList.toggle("minimized", state.minimized);
    minimizeBtn.setAttribute("aria-pressed", String(state.minimized));
    minimizeBtn.setAttribute("aria-label", state.minimized ? "Expand chat" : "Minimize chat");
    if (!state.minimized) { scrollToEnd(); input.focus(); }
  }

  launcher.addEventListener("click", toggle);
  closeBtn.addEventListener("click", close);
  minimizeBtn.addEventListener("click", function (e) { e.stopPropagation(); minimize(); });
  head.addEventListener("click", function (e) {
    if (state.minimized && !closeBtn.contains(e.target)) minimize(false);
  });
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    sendMessage(input.value);
  });
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      sendMessage(input.value);
    }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && state.open) close();
  });

  window.InterneeChat = {
    open: open,
    close: close,
    toggle: toggle,
    send: function (text) { open(); sendMessage(text); },
    sessionId: function () { return state.sessionId; },
    destroy: function () {
      clearTimeout(closeTimer);
      root.remove();
      delete window.InterneeChat;
    }
  };
})();
