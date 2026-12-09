import DefaultTheme from 'vitepress/theme'
import type { Theme } from 'vitepress'
import './custom.css'

export default {
  extends: DefaultTheme,
  enhanceApp() {
    if (typeof window === 'undefined' || typeof document === 'undefined') return
    const syncFavicon = () => {
      const isDark = document.documentElement.classList.contains('dark')
      const href = isDark ? '/keeper-desk/logo-dark.svg' : '/keeper-desk/logo-light.svg'
      let link = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
      if (!link) {
        link = document.createElement('link')
        link.rel = 'icon'
        link.type = 'image/svg+xml'
        document.head.appendChild(link)
      }
      if (link.getAttribute('href') !== href) {
        link.setAttribute('href', href)
      }
    }
    syncFavicon()
    const observer = new MutationObserver(syncFavicon)
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class'],
    })
  },
} satisfies Theme
