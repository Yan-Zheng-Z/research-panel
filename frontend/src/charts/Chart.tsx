import { useEffect, useRef, useState } from 'react'
import * as echarts from 'echarts'
import type { EChartsOption } from 'echarts'

function isDark(): boolean {
  return document.documentElement.getAttribute('data-theme') === 'dark'
}

/** ECharts 封装：透明背景、自适应尺寸、卸载释放、暗色跟随 <html data-theme> */
export function Chart({ option, height }: { option: EChartsOption; height: number }) {
  const el = useRef<HTMLDivElement>(null)
  const chart = useRef<ReturnType<typeof echarts.init> | null>(null)
  const optionRef = useRef(option)
  optionRef.current = option
  const [dark, setDark] = useState(isDark)

  useEffect(() => {
    const mo = new MutationObserver(() => setDark(isDark()))
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => mo.disconnect()
  }, [])

  useEffect(() => {
    if (!el.current) return
    const c = echarts.init(el.current, dark ? 'dark' : undefined, { renderer: 'canvas' })
    chart.current = c
    c.setOption({ ...optionRef.current, backgroundColor: 'transparent' }, true)
    const ro = new ResizeObserver(() => c.resize())
    ro.observe(el.current)
    return () => {
      ro.disconnect()
      c.dispose()
      chart.current = null
    }
  }, [dark])

  useEffect(() => {
    chart.current?.setOption({ ...option, backgroundColor: 'transparent' }, true)
  }, [option])

  return <div ref={el} style={{ width: '100%', height }} />
}
