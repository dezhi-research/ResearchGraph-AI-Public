"use strict";

function drawCanvas(ordered,visible,edges,focusId) {
  const host=$("network"), plane=el("div","plane");
  const width=760, height=448;
  const lines=svg("svg",{width,height,"aria-hidden":true});
  plane.append(lines);
  host.replaceChildren(plane);
  const points=new Map(), links=[];
  const columns=[visible.filter(n=>n.type==="author"),ordered,visible.filter(n=>n.type!=="author")];
  const names={author:"署名",topic:"主题",keyword:"关键词",paper:"论文"};
  columns.forEach((column,i)=>column.forEach((node,j)=>{
    const current=node.id==="paper:"+focusId;
    const label=current?"中心论文":names[node.type]+(node.rank?" "+String(node.rank).padStart(2,"0"):"");
    const b=button("","vertex "+node.type+(current?" central":""),()=>{
      if(node.type==="paper") detail(library.get(node.id.slice(6)));
      else facetDetail(node);
    });
    b.title=label+" · "+node.label;
    b.setAttribute("aria-label",b.title);
    b.append(el("small",null,label),el("span",null,node.label));
    plane.append(b);
    const point={b,x:[110,380,650][i],y:height/2+(j-(column.length-1)/2)*60};
    points.set(node.id,point);
    b.onmouseenter=()=>highlight(node.id);
    b.onfocus=()=>{
      highlight(node.id);
      if(b.matches(":focus-visible")) {
        host.scrollLeft=host.scrollTop=0;
        dx=(width/2-point.x)*scale;
        dy=(height/2-point.y)*scale;
        transform();
      }
    };
    b.onblur=b.onmouseleave=()=>highlight(null);
  }));
  for(const e of edges) {
    if(!points.has(e.target)) continue;
    const line=svg("path",{class:"wire "+e.type});
    lines.append(line);
    links.push({...e,line});
  }
  function highlight(id) {
    const adjacent=new Set([id]);
    for(const e of links) {
      const hit=e.source===id||e.target===id;
      e.line.classList.toggle("lit",hit);
      e.line.classList.toggle("dim",!!id&&!hit);
      if(hit) {adjacent.add(e.target);adjacent.add(e.source);}
    }
    for(const [key,p] of points) p.b.classList.toggle("dim",!!id&&!adjacent.has(key));
  }
  function arrange() {
    for(const {b,x,y} of points.values()) {
      b.style.left=x+"px";
      b.style.top=y+"px";
    }
    for(const {line,source,target} of links) {
      const a=points.get(source), b=points.get(target), mid=(a.x+b.x)/2;
      line.setAttribute("d",["M",a.x,a.y,"C",mid,a.y,mid,b.y,b.x,b.y].join(" "));
    }
  }
  arrange();
  const clamp=(v,min,max)=>Math.max(min,Math.min(v,max));
  let zoom=1,dx=0,dy=0,scale=1,drag=null;
  function transform() {
    const base=Math.min(host.clientWidth/width,host.clientHeight/height);
    scale=Math.max(.72,base)*zoom;
    const limitX=Math.max(0,(width*scale-host.clientWidth)/2);
    const limitY=Math.max(0,(height*scale-host.clientHeight)/2);
    dx=clamp(dx,-limitX,limitX);
    dy=clamp(dy,-limitY,limitY);
    plane.style.transform="translate("+dx+"px,"+dy+"px) scale("+scale+")";
    $("zoomLevel").textContent=Math.round(zoom*100)+"%";
    $("zoomOut").disabled=zoom<=.5;
    $("zoomIn").disabled=zoom>=2;
  }
  $("zoomIn").onclick=()=>{zoom=Math.min(2,zoom+.25);transform();};
  $("zoomOut").onclick=()=>{zoom=Math.max(.5,zoom-.25);transform();};
  $("resetGraph").onclick=()=>drawCanvas(ordered,visible,edges,focusId);
  graphResize?.disconnect();
  graphResize=new ResizeObserver(transform);
  graphResize.observe(host);
  transform();
  let suppressClick=false;
  plane.addEventListener("click",e=>{
    if(suppressClick&&e.detail) {
      e.stopPropagation();
      e.preventDefault();
    }
  },true);
  host.onpointerdown=e=>{
    suppressClick=false;
    if(!e.isPrimary||e.button!==0) return;
    const point=[...points.values()].find(p=>p.b.contains(e.target));
    const target=point?.b||host;
    target.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,ox:point?.x??dx,oy:point?.y??dy,point};
  };
  host.onpointermove=e=>{
    if(drag?.id!==e.pointerId) return;
    const x=e.clientX-drag.x,y=e.clientY-drag.y;
    if(!drag.moved&&Math.hypot(x,y)<4) return;
    drag.moved=true;
    if(drag.point) {
      drag.point.x=clamp(drag.ox+x/scale,108,width-108);
      drag.point.y=clamp(drag.oy+y/scale,27,height-27);
      arrange();
    } else {
      dx=drag.ox+x;
      dy=drag.oy+y;
      transform();
    }
  };
  host.onpointercancel=host.onlostpointercapture=e=>{
    if(drag?.id===e.pointerId) drag=null;
  };
  host.onpointerup=e=>{
    if(drag?.id!==e.pointerId) return;
    if(drag.moved) {
      suppressClick=true;
    }
    drag=null;
  };
}
let graphResize;
