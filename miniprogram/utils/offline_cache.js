// 本地离线备份数据集（断网时自动接管，满足 30 秒内切换要求）
module.exports = {
  items: [
    {
      id: 'XWX-OFFLINE01',
      post_type: 'found',
      title: '棕色皮质笔记本（附铜色钥匙）',
      category: '学习文具',
      location: '图书馆',
      event_date: '2026-11-28',
      description: '图书馆三楼东区自习桌拾获，棕色硬皮封皮带黑色绑带。',
      contact_masked: '138****5678',
      publisher_name: '林同学',
      status: '待认领',
      status_locked: false
    },
    {
      id: 'XWX-OFFLINE02',
      post_type: 'found',
      title: '深海蓝不锈钢保温杯',
      category: '生活用品',
      location: '教学楼',
      event_date: '2026-11-29',
      description: '二教 305 教室课后遗留，深蓝色磨砂杯身带白色环带。',
      contact_masked: '139****4321',
      publisher_name: '陈同学',
      status: '待认领',
      status_locked: false
    }
  ]
};
