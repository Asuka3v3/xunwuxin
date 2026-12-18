App({
  globalData: {
    apiBase: 'http://127.0.0.1:8080',
    offlineMode: false,
    selectedItemId: ''
  },
  onLaunch() {
    console.log('寻物芯小程序启动，后端地址：', this.globalData.apiBase);
  }
});
