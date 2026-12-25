import {h} from 'vue'
export const pageTitles = {operate:'运动控制',collect:'采集建图',map:'自主导航',replay:'数据管理',faces:'人脸录入',orin:'机载管理'}

export const paths={
  cards:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  list:'M3 5h2m4 0h12M3 12h2m4 0h12M3 19h2m4 0h12',
  play:'M6 4l13 8-13 8z',
  prevFrame:'M5 5v14M19 5v14L8 12z',
  nextFrame:'M19 5v14M5 5v14l11-7z',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  fold:'M3 4h18v16H3zM9 4v16m7-10-2 2 2 2',
  focus:'M2 8h20v12H2zM2 4h20M7 8v12',
  expand:'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6',
  close:'M5 5l14 14M5 19 19 5',
  plus:'M4 12h16M12 4v16',
  minus:'M4 12h16',
  reset:'M3 11a9 9 0 1 1 2 7M3 4v7h7',
  scan:'M21.8 10a10 10 0 1 1-7.7-7.8M17 11a5 5 0 1 1-4-4M12 12l9-9M12 12h.1',
  cam:'M2 6h13v12H2zm13 4 7-4v12l-7-4',
  dog:'M5 7h11l2-3h3l1 5h-5l-2 4H6zm0 0L2 5m5 8-3 3 2 5m5-8-2 6m6-6 3 3-2 5m-3-8-1 6',
  pulse:'M2 12h5l3-9 4 18 3-9h5',
  joints:'M5 5l6 5m2 4 6 5m0-14-6 5m-2 4-6 5M9 12a3 3 0 1 1 6 0 3 3 0 1 1-6 0M4 4h2v2H4zM18 4h2v2h-2zM4 18h2v2H4zM18 18h2v2h-2z',
  data:'M4 6a8 3.5 0 1 0 16 0 8 3.5 0 1 0-16 0v12a8 3.5 0 0 0 16 0V6M4 12a8 3.5 0 0 0 16 0',
  map:'M3 5l6-3 6 3 6-3v17l-6 3-6-3-6 3zM9 2v17m6-14v17',
  battery:'M2 7h18v10H2zM23 10v4M5 10v4m3-4v4m3-4v4m3-4v4',
  clock:'M2 12a10 10 0 1 1 20 0 10 10 0 1 1-20 0M12 6v6l4 2',
  next:'M9 6l6 6-6 6',
  settings:'M9.5 3 10 2h4l.6 2.4 2.1 1.2L19 5l2 3.5-1.8 1.9v3.2l1.8 1.9-2 3.5-2.3-.6-2.1 1.2L14 22h-4l-.6-2.4-2.1-1.2L5 19l-2-3.5 1.8-1.9v-3.2L3 8.5 5 5l2.3.6 2.1-1.2zM8.5 12a3.5 3.5 0 1 0 7 0 3.5 3.5 0 1 0-7 0',
  grid:'M3 3h18v18H3zM3 9h18M3 15h18M9 3v18M15 3v18',
  wifi:'M2 8a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0m-10 4a5 5 0 0 1 7 0M12 19h.01',
  lab:'M12 2 2.8 7v10l9.2 5 9.2-5V7zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5',
  layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  warning:'M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3zM12 9v4m0 3v.3',
  checked:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M8 12l3 3 5-6',
  find:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
  upload:'M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5',
  trash:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  edit:'M4 20l4-1L21 6l-3-3L5 16zM15 6l3 3',
  ruler:'M3 15 15 3l6 6L9 21zM6 12l3 3m0-6 2 2m1-5 3 3',
  trail:'M6 6a2.5 2.5 0 1 0 0 .1M6 6h10a3 3 0 0 1 0 6H8a3 3 0 0 0 0 6h10m5 0a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0',
  back:'M4 12h16M11 5l-7 7 7 7',
  more:'M5 12h.2M12 12h.2M19 12h.2',
  loop:'M3 11V8l3-3h14m-4-3 4 3-4 3M21 13v3l-3 3H4m4 3-4-3 4-3',
  tasks:'M3 5l2 2 4-4M12 5h9M3 12l2 2 4-4M12 12h9M3 19l2 2 4-4M12 19h9',
  pause:'M6 4h4v16H6zM14 4h4v16h-4z',
  replay:'M3.5 11a8.5 8.5 0 1 1 2.2 6.8M3.5 4.5V11H10',
  chip:'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',
}
export function SvgIcon({name,size=16}){
  return h('svg',{'aria-hidden':'true',width:size,height:size,viewBox:'0 0 24 24',fill:'none',
    stroke:'currentColor','stroke-width':1.75,'stroke-linecap':'round','stroke-linejoin':'round'},
    [h('path',{d:paths[name]})])
}

export async function sensorRequest(url, payload, timeout=15000, decode=res=>res.json()){
  const options={cache:'no-store',signal:AbortSignal.timeout(timeout)}
  if(payload!==undefined){
    options.method='POST'
    options.headers={'Content-Type':'application/json'}
    options.body=JSON.stringify(payload)
  }
  const response=await fetch(url,options)
  if(!response.ok)throw Error((await response.json()).error||'请求失败')
  return decode(response)
}
