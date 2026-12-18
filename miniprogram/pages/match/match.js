const { request } = require('../../utils/api');
Page({
  data: { tempImagePath: '', imageBase64: '', results: [] },
  chooseQueryImage() {
    wx.chooseMedia({
      count: 1,
      mediaType: ['image'],
      sizeType: ['compressed'],
      success: (res) => {
        const path = res.tempFiles[0].tempFilePath;
        const b64 = wx.getFileSystemManager().readFileSync(path, 'base64');
        this.setData({ tempImagePath: path, imageBase64: 'data:image/jpeg;base64,' + b64 });
      }
    });
  },
  async runMatch() {
    if (!this.data.imageBase64) return wx.showToast({ title: '请先从本地选取图片', icon: 'none' });
    const res = await request('/api/match', 'POST', { image_base64: this.data.imageBase64 });
    this.setData({ results: res.results || [] });
  },
  goClaim(e) {
    getApp().globalData.selectedItemId = e.currentTarget.dataset.id;
    wx.switchTab({ url: '/pages/claim/claim' });
  }
});