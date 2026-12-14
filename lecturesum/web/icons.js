const s = (d) => `<svg viewBox="0 0 24 24">${d}</svg>`;
export const icons = {
  logo: s('<path d="M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4"/>'),
  home: s('<path d="M3 11 12 4l9 7v9H3z"/>'),
  history: s('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
  calendar: s('<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>'),
  cards: s('<rect x="4" y="6" width="14" height="14" rx="2"/><path d="M8 3h12v12"/>'),
  settings: s('<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"/>'),
  search: s('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>'),
  book: s('<path d="M4 19V5a2 2 0 0 1 2-2h12v16H6a2 2 0 0 0-2 2Z"/>'),
  upload: s('<path d="M12 3v12m0 0-4-4m4 4 4-4M4 17v3h16v-3"/>'),
};
export const typeInfo = {
  lecture: { emoji: '🎓', color: '#3b82f6', label: 'เลคเชอร์' },
  meeting: { emoji: '👥', color: '#30d158', label: 'ประชุม' },
  memo: { emoji: '💡', color: '#ff375f', label: 'Voice memo' },
};
