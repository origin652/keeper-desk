import { defineConfig } from 'vitepress'

export default defineConfig({
  base: '/keeper-desk/',
  lang: 'zh-CN',
  title: 'Keeper Desk',
  description: 'CoC 7e 单人桌面跑团工作室 · 入门指南与守秘人架构文档',
  lastUpdated: true,
  cleanUrls: true,
  head: [
    ['link', { id: 'docs-favicon', rel: 'icon', type: 'image/svg+xml', href: '/keeper-desk/logo.svg' }],
  ],
  themeConfig: {
    logo: {
      light: '/logo-light.svg',
      dark: '/logo-dark.svg',
      alt: 'Keeper Desk',
    },
    siteTitle: 'Keeper Desk',
    nav: [
      { text: '快速入门', link: '/guide/install', activeMatch: '/guide/(intro|install|acp-setup|start-campaign|chargen)' },
      { text: '游玩与工作台', link: '/guide/playing', activeMatch: '/guide/(playing|workspace|utilities)' },
      { text: '云同步与部署', link: '/guide/cloud-sync', activeMatch: '/guide/(cloud-sync|linux-server)' },
      { text: '规则包开发', link: '/developer/ruleset-pack', activeMatch: '/developer/' },
      { text: 'KP 提示词', link: '/guide/kp-prompt' },
      { text: '下载 Release', link: 'https://github.com/origin652/keeper-desk/releases' },
    ],
    sidebar: [
      {
        text: '入门指南',
        items: [
          { text: '项目介绍', link: '/guide/intro' },
          { text: '安装与启动', link: '/guide/install' },
          { text: '连接官方 ACP', link: '/guide/acp-setup' },
          { text: '开始一场游戏', link: '/guide/start-campaign' },
          { text: '调查员车卡', link: '/guide/chargen' },
        ],
      },
      {
        text: '游玩与工作台',
        items: [
          { text: '核心游玩与控骰规则', link: '/guide/playing' },
          { text: '右侧工作台与规则速查', link: '/guide/workspace' },
          { text: '防作弊撤回与额度显示', link: '/guide/utilities' },
        ],
      },
      {
        text: '开发者 · 规则包与模组构建',
        items: [
          { text: '规则包与扩展模组构建指南', link: '/developer/ruleset-pack' },
        ],
      },
      {
        text: '进阶与守秘人守则',
        items: [
          { text: '端到端加密云同步', link: '/guide/cloud-sync' },
          { text: 'Linux Server 部署指南', link: '/guide/linux-server' },
          { text: 'KP 执业守则完整提示词', link: '/guide/kp-prompt' },
        ],
      },
    ],
    socialLinks: [
      { icon: 'github', link: 'https://github.com/origin652/keeper-desk' },
    ],
    search: {
      provider: 'local',
      options: {
        translations: {
          button: { buttonText: '搜索文档', buttonAriaLabel: '搜索文档' },
          modal: {
            noResultsText: '未找到相关内容',
            resetButtonTitle: '清除搜索条件',
            footer: { selectText: '选择', navigateText: '切换', closeText: '关闭' },
          },
        },
      },
    },
    outline: {
      label: '本页目录',
      level: [2, 3],
    },
    docFooter: {
      prev: '上一节',
      next: '下一节',
    },
    lastUpdated: {
      text: '最近更新',
    },
    darkModeSwitchLabel: '外观主题',
    lightModeSwitchTitle: '切换到浅色模式',
    darkModeSwitchTitle: '切换到深色模式',
    sidebarMenuLabel: '目录',
    returnToTopLabel: '回到顶部',
    footer: {
      message: '基于 MIT 许可证开源 · 友情链接：<a href="https://linux.do/" target="_blank" rel="noopener noreferrer">LINUX DO</a>',
      copyright: 'Copyright © 2026 origin652',
    },
  },
})
