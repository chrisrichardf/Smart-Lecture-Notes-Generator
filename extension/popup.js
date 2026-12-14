const status = document.getElementById('status');
const go = document.getElementById('go');
const appInput = document.getElementById('app');

chrome.storage.sync.get({ app: DEFAULT_APP }, ({ app }) => { appInput.value = app; });
appInput.addEventListener('change', () => chrome.storage.sync.set({ app: appInput.value.trim() || DEFAULT_APP }));

// Ask for access to a server address other than this computer (needed to send it the captions).
async function allowServer(base) {
  if (/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(base)) return true;
  try { return await chrome.permissions.request({ origins: [new URL(base).origin + '/*'] }); } catch (e) { return false; }
}

chrome.tabs.query({ active: true, currentWindow: true }, ([tab]) => {
  const url = (tab && tab.url) || '';
  const isVideo = /youtube\.com\/(watch|shorts|live)|youtu\.be\//.test(url);
  const isPlaylist = /youtube\.com\/playlist\?list=/.test(url);
  if (!isVideo && !isPlaylist) {
    status.textContent = 'Open a YouTube video or playlist, then click here.';
    return;
  }
  status.textContent = isPlaylist ? 'Playlist found. Make a study guide for it?' : 'Video found. Make notes for it?';
  go.disabled = false;
  go.onclick = async () => {
    go.disabled = true;
    const base = (appInput.value.trim() || DEFAULT_APP).replace(/\/+$/, '');
    await chrome.storage.sync.set({ app: base });
    let target = `${base}/?url=${encodeURIComponent(url)}`;
    if (isVideo && await allowServer(base)) {
      target = await notesUrlFor(tab, url, (msg) => { status.textContent = msg; });
    }
    chrome.tabs.create({ url: target });
    window.close();
  };
});
