import { useEffect, useState } from 'react'
import { ConfigProvider, theme, type ThemeConfig } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { SelectionProvider } from './state/selection'
import { Shell } from './shell/Shell'

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

function useSystemDark(): boolean {
  const [dark, setDark] = useState(() => window.matchMedia('(prefers-color-scheme: dark)').matches)
  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const on = (e: MediaQueryListEvent) => setDark(e.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return dark
}

// 玻璃主题：容器用半透明底色，弹出层更不透明；模糊效果见 index.css
function glassTheme(dark: boolean): ThemeConfig {
  const tint = dark ? '13,21,36' : '255,255,255'
  return {
    algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm,
    token: {
      colorPrimary: '#4f8cff',
      borderRadius: 9,
      borderRadiusLG: 12,
      colorText: dark ? '#e7ecf5' : '#1b2333',
      colorTextSecondary: dark ? '#93a0b8' : '#5b6577',
      colorBgLayout: 'transparent',
      colorBgContainer: `rgba(${tint},${dark ? 0.62 : 0.55})`,
      colorBgElevated: `rgba(${tint},${dark ? 0.86 : 0.78})`,
      colorBorder: dark ? 'rgba(255,255,255,0.14)' : 'rgba(15,23,42,0.12)',
      colorBorderSecondary: dark ? 'rgba(255,255,255,0.08)' : 'rgba(15,23,42,0.07)',
    },
    components: {
      Table: { colorBgContainer: 'transparent', headerBg: `rgba(${tint},0.35)`, rowHoverBg: `rgba(${tint},0.45)` },
      Input: { colorBgContainer: `rgba(${tint},${dark ? 0.7 : 0.62})` },
      InputNumber: { colorBgContainer: `rgba(${tint},${dark ? 0.7 : 0.62})` },
      Button: { defaultBg: `rgba(${tint},0.5)` },
    },
  }
}

export default function App() {
  const dark = useSystemDark()
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  }, [dark])
  return (
    <ConfigProvider locale={zhCN} theme={glassTheme(dark)}>
      <QueryClientProvider client={queryClient}>
        <SelectionProvider>
          <Shell />
        </SelectionProvider>
      </QueryClientProvider>
    </ConfigProvider>
  )
}
