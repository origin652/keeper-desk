import type { CapacitorConfig } from '@capacitor/cli'

const config: CapacitorConfig = {
  appId: 'com.keeperdesk.mobile',
  appName: 'Keeper Desk',
  webDir: '../frontend/dist',
  server: {
    // HTTPS scheme guarantees Secure Context for browser WebCrypto AES-256-GCM E2EE
    androidScheme: 'https',
    cleartext: false,
  },
  android: {
    allowMixedContent: false,
    backgroundColor: '#18191b',
  },
}

export default config
