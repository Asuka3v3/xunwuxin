const { request } = require('../../utils/api');
Page({
  data: {
    tempImagePath: '',
    imageBase64: '',
    title: '',
    category: '生活用品',
    location: '图书馆',
    event_date: '2026-12-01',
    contact: '',
    description: ''
  },
  onInput(e) { this.setData({ [e.currentTarget.dataset.field]: e.detail.value }); },
  choosePhoto() {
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
  async submitForm() {
    if (!this.data.imageBase64 || this.data.title.length < 2) {
      return wx.showToast({ title: '请先选图并填写完整标题', icon: 'none' });
    }
    try {
      const res = await request('/api/items', 'POST', {
        post_type: 'found',
        title: this.data.title,
        category: this.data.category,
        location: this.data.location,
        event_date: this.data.event_date,
        contact: this.data.contact,
        description: this.data.description,
        image_base64: this.data.imageBase64
      });
      wx.showToast({ title: '发布成功', icon: 'success' });
      getApp().globalData.selectedItemId = res.item.id;
      wx.switchTab({ url: '/pages/claim/claim' });
    } catch (err) {
      wx.showToast({ title: err.message, icon: 'none' });
    }
  }
});