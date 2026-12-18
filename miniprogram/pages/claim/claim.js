const { request } = require('../../utils/api');
Page({
  data: { item: null, msgText: '' },
  async onShow() {
    const id = getApp().globalData.selectedItemId;
    if (!id) return this.setData({ item: null });
    const res = await request('/api/items/' + id);
    if (res.item) this.setData({ item: res.item });
  },
  onMsgInput(e) { this.setData({ msgText: e.detail.value }); },
  async sendMsg() {
    if (!this.data.item || this.data.msgText.length < 2) return;
    const res = await request(`/api/items/${this.data.item.id}/messages`, 'POST', {
      sender_role: '失主', sender_name: '校园同学', content: this.data.msgText
    });
    this.setData({ item: res.item, msgText: '' });
    wx.showToast({ title: '已发送并通知对方', icon: 'success' });
  },
  async confirmClaimed() {
    try {
      const res = await request(`/api/items/${this.data.item.id}/status`, 'POST', { status: '已认领', auto_delete: true });
      if (res.deleted) {
        getApp().globalData.selectedItemId = '';
        this.setData({ item: null });
        wx.showToast({ title: '已认领并自动删除', icon: 'success' });
        setTimeout(() => wx.switchTab({ url: '/pages/search/search' }), 800);
      } else {
        this.setData({ item: res.item });
      }
    } catch (err) {
      wx.showToast({ title: err.message, icon: 'none' });
    }
  }
});