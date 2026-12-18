const offlineCache = require('./offline_cache');

function request(path, method = 'GET', data = {}) {
  const app = getApp();
  const base = app.globalData.apiBase;
  return new Promise((resolve, reject) => {
    if (app.globalData.offlineMode) {
      return resolve({ ok: true, offline: true, items: offlineCache.items });
    }
    wx.request({
      url: `${base}${path}`,
      method,
      data,
      timeout: 5000,
      header: { 'Content-Type': 'application/json' },
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data);
        } else {
          reject(new Error((res.data && res.data.error) || '接口请求失败'));
        }
      },
      fail() {
        // 断网自动降级至离线备份库
        app.globalData.offlineMode = true;
        wx.showToast({ title: '已切换离线备份', icon: 'none' });
        resolve({ ok: true, offline: true, items: offlineCache.items });
      }
    });
  });
}

module.exports = { request };
