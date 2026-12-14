const browser = Object.fromEntries(
  ['window', 'document', 'localStorage', 'sessionStorage', 'fetch', 'EventSource', 'location', 'navigator', 'console',
   'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'requestAnimationFrame', 'cancelAnimationFrame',
   'URL', 'URLSearchParams', 'FormData', 'Blob', 'File', 'FileReader', 'XMLHttpRequest', 'AbortController', 'Event',
   'CustomEvent', 'MediaRecorder', 'AudioContext', 'webkitAudioContext', 'IntersectionObserver', 'ResizeObserver',
   'MutationObserver', 'Audio', 'Image', 'TextDecoder', 'TextEncoder', 'WebSocket', 'crypto', 'performance', 'atob',
   'btoa', 'confirm', 'alert', 'matchMedia', 'getComputedStyle', 'DOMParser', 'structuredClone',
   'queueMicrotask', 'Worker', 'indexedDB', 'Notification', 'HTMLElement', 'NodeFilter', 'Node', 'Element', 'KeyboardEvent', 'DataTransfer'].map((n) => [n, 'readonly']));
export default [{
  files: ['**/*.js'],
  ignores: ['**/vendor/**'],
  languageOptions: { ecmaVersion: 2022, sourceType: 'module', globals: browser },
  rules: { 'no-undef': 'error', 'no-unused-vars': ['warn', { caughtErrors: 'none' }] },
}];
