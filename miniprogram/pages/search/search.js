const { request } = require('../../utils/api');
Page({
  data: {
    categories: ['全部', '数码电子', '生活用品', '证件卡套', '学习文具', '箱包服饰', '其他物品'],
    locations: ['全部', '图书馆', '教学楼', '食堂', '操场', '宿舍区'],
    selectedCategory: '全部',
    selectedLocation: '全部',
    keyword: '',
    items: []
  },
  onShow() { this.loadItems(); },
  onKeyword(e) { this.setData({ keyword: e.detail.value }); },
  onCategoryChange(e) { this.setData({ selectedCategory: this.data.categories[e.detail.value] }); },
  onLocationChange(e) { this.setData({ selectedLocation: this.data.locations[e.detail.value] }); },
  async loadItems() {
    const q = `?category=${encodeURIComponent(this.data.selectedCategory)}&location=${encodeURIComponent(this.data.selectedLocation)}&keyword=${encodeURIComponent(this.data.keyword)}`;
    const res = await request('/api/items' + q);
    this.setData({ items: res.items || [] });
  },
  goClaim(e) {
    getApp().globalData.selectedItemId = e.currentTarget.dataset.id;
    wx.switchTab({ url: '/pages/claim/claim' });
  }
});