import { expect, it } from 'vitest'
import { fmtIndicator } from './FinanceTab'

it('财务指标按名称选择单位', () => {
  expect(fmtIndicator('流动比率', 1.234)).toBe('1.23')
  expect(fmtIndicator('速动比率', 0.8)).toBe('0.80')
  expect(fmtIndicator('现金比率', 0.5)).toBe('0.50')
  expect(fmtIndicator('权益乘数', 1.45)).toBe('1.45')
  expect(fmtIndicator('应收账款周转率', 57047.3)).toBe('57047.30 次')
  expect(fmtIndicator('存货周转率', 0.31)).toBe('0.31 次')
  expect(fmtIndicator('存货周转天数', 1160.37)).toBe('1160.4 天')
  expect(fmtIndicator('销售净利率', 52.3)).toBe('52.30%')
  expect(fmtIndicator('产权比率', 23.1)).toBe('23.10%')
  expect(fmtIndicator('所得税/利润总额', 25)).toBe('25.00%')
  expect(fmtIndicator('营业总收入', 1.7e11)).toBe('1700.00 亿')
  expect(fmtIndicator('基本每股收益', 68.64)).toBe('68.64')
  expect(fmtIndicator('营业总收入', null)).toBe('—')
  expect(fmtIndicator('备注', '无')).toBe('无')
})
