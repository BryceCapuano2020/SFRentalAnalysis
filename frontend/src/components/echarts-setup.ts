// Modular ECharts core: registers only what the app's option builders use
// (Chart.tsx renders everything through this). echarts' default entry pulls
// every chart/component/renderer (~1.1 MB); the core build + explicit
// registration ships just the pieces below.
//
// Inventory (keep in sync with src/components/charts/options.ts and every
// EChartsOption built elsewhere — NegotiationClimate.tsx, ListingDetail.tsx):
//   series types : line, bar                          -> LineChart, BarChart
//   components   : grid (+ axisPointer), tooltip,      -> GridComponent,
//                  legend                                 TooltipComponent,
//                                                          LegendComponent
//   renderer     : canvas (Chart.tsx opts.renderer)    -> CanvasRenderer
// No dataZoom/markLine/markPoint/markArea/visualMap/toolbox/title/timeline/
// graphic/dataset/aria usage anywhere in the app's option objects.
import * as echarts from 'echarts/core';
import { LineChart, BarChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer]);

export default echarts;
