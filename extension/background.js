// Right-click menu: "Make study notes" on YouTube pages and links.
importScripts('captions.js');

const VIDEO_RE = /youtube\.com\/(watch|shorts|live)|youtu\.be\//;

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: 'edumind-notes',
    title: 'Make study notes with EduMind',
    contexts: ['page', 'link', 'video'],
    documentUrlPatterns: ['https://www.youtube.com/*', 'https://m.youtube.com/*'],
    targetUrlPatterns: ['https://www.youtube.com/*', 'https://youtu.be/*', 'https://m.youtube.com/*'],
  });
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== 'edumind-notes') return;
  const target = info.linkUrl || info.pageUrl || (tab && tab.url);
  // Captions can only be read from the video open in this tab, not from a link to another one.
  const sameVideo = !info.linkUrl && tab && VIDEO_RE.test(tab.url || '');
  const url = sameVideo ? await notesUrlFor(tab, target) : `${await appBase()}/?url=${encodeURIComponent(target)}`;
  chrome.tabs.create({ url });
});
