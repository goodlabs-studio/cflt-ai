import sys, os
D = sys.argv[1]
CSS = """*{box-sizing:border-box;margin:0;padding:0}
body{background:#fff;font-family:Inter,Arial,Helvetica,sans-serif;color:#0F172A;position:relative}
.zone{position:absolute;border:1px solid #C9D3DE;border-radius:14px;background:#F3F7FA}
.zone .cap{position:absolute;left:26px;top:20px;font-weight:700;letter-spacing:2px;font-size:20px}
.zone .foot{position:absolute;left:0;right:0;bottom:30px;text-align:center;color:#5B6478;font-size:18px}
.box{position:absolute;border:1.5px solid #5B6478;border-radius:6px;background:#fff;padding:16px 20px}
.box h3{font-size:23px;font-weight:700;margin-bottom:6px;display:flex;align-items:center;justify-content:space-between}
.box .d{color:#5B6478;font-size:17px;margin-bottom:10px}
.box .m{font-family:Menlo,Consolas,monospace;font-size:15px;line-height:1.7;white-space:nowrap}
.blue{border-color:#0F8FC2;background:#EBF5FB}.green{border-color:#1E9E5A;background:#EAF6EF}
.amber{border-color:#D98E04;background:#FEF6E6}.gray{border:1.5px dashed #9AA3B2;background:#F7F8FA}
.badge{font-size:13px;font-weight:700;letter-spacing:1px;color:#fff;border-radius:13px;padding:5px 12px}
.b-blue{background:#0F8FC2}.b-green{background:#1E9E5A}.b-amber{background:#D98E04}.b-gray{background:#9AA3B2}
.lbl{position:absolute;font-size:16px;font-weight:700;background:#F3F7FA;padding:2px 8px;text-align:center}
.risk{position:absolute;border:1.5px solid #E64545;background:#FDECEC;color:#D03030;border-radius:4px;font-weight:700;font-size:16px;text-align:center;padding:16px}
svg{position:absolute;left:0;top:0;z-index:1}
.box,.lbl,.risk{z-index:2}"""
MK = """<defs>%s</defs>""" % "".join(
 f'<marker id="{k}" markerUnits="userSpaceOnUse" markerWidth="14" markerHeight="14" refX="12" refY="7" orient="auto-start-reverse"><path d="M0,0 L14,7 L0,14 z" fill="{c}"/></marker>'
 for k,c in [("ab","#0F8FC2"),("ag","#1E9E5A"),("aa","#D98E04"),("ak","#0F172A"),("ax","#9AA3B2")])
def page(w,h,body,svg):
    return f'<!DOCTYPE html>\n<!-- Source for this PNG. Render: Chrome headless at {w}x{h} (DESIGN.md 11.3). -->\n<html><head><meta charset="utf-8"><style>{CSS}\nbody{{width:{w}px;height:{h}px}}</style></head><body><svg width="{w}" height="{h}">{MK}{svg}</svg>{body}</body></html>'
def box(x,y,w,h,cls,title,badge,bcls,desc,mono):
    b = f'<span class="badge {bcls}">{badge}</span>' if badge else ''
    return f'<div class="box {cls}" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px"><h3>{title} {b}</h3><div class="d">{desc}</div><div class="m">{mono}</div></div>'
def lbl(x,y,w,text,color):
    return f'<div class="lbl" style="left:{x}px;top:{y}px;width:{w}px;color:{color}">{text}</div>'
CLIENT = 'bootstrap.servers=glkc-&lt;sw&gt;-&lt;se&gt;.global.glb.confluent.cloud:9092<br>metadata.recovery.strategy=rebootstrap'
def host(c): return f'lkc-{c}.&lt;dns-domain&gt;.&lt;region&gt;.aws.confluent.cloud'
def state(title, foot, dns_cluster, dns_extra, a, b, link, client_path):
    W,H=1920,800
    body=f'<div class="zone" style="left:30px;top:20px;width:1860px;height:760px"><div class="cap">{title}</div><div class="foot">{foot}</div></div>'
    body+=box(80,85,840,150,"","Client","", "","Kafka 4.0+ producer or consumer",CLIENT)
    body+=box(1000,85,840,150,"","Global URL lookup","","",f"Public DNS answer leads to cluster {dns_cluster}'s private hostname",f"{host(dns_cluster.lower())}<br>{dns_extra}")
    body+=a+b
    svg='<line x1="922" y1="160" x2="996" y2="160" stroke="#0F172A" stroke-width="2" marker-end="url(#ak)"/>'
    s2,b2=client_path; svg+=s2; body+=b2
    s3,b3=link; svg+=s3; body+=b3
    return page(W,H,body,svg)
CA=(80,380,700,270); CB=(1140,380,700,270)
pl_a=('<line x1="430" y1="237" x2="430" y2="374" stroke="#0F8FC2" stroke-width="3" marker-end="url(#ab)"/>', lbl(350,298,160,"PrivateLink A","#0F8FC2"))
pl_b=('<line x1="1490" y1="237" x2="1490" y2="374" stroke="#0F8FC2" stroke-width="3" marker-end="url(#ab)"/>', lbl(1410,298,160,"PrivateLink B","#0F8FC2"))
files={}
files["state1"]=state("STEADY STATE","Clients write to cluster A. Cluster B mirrors every topic, offset and ACL.","A","private zone: region A endpoint IPs",
  box(*CA,"blue","Cluster A","ACTIVE","b-blue","Region A","topics: read/write<br>pair phase: READY_TO_FAILOVER"),
  box(*CB,"green","Cluster B","MIRROR","b-green","Region B","mirror topics: read-only<br>offsets and ACLs synced"),
  ('<line x1="784" y1="515" x2="1134" y2="515" stroke="#1E9E5A" stroke-width="3" marker-end="url(#ag)"/>', lbl(850,478,220,"dr-link mirrors A to B","#1E9E5A")), pl_a)
files["state2"]=state("PLANNED FAILOVER","Waits for lag to drain, so it is designed not to lose data. Clients rebootstrap to B. Fail back with another planned call.","B","private zone: region B endpoint IPs",
  box(*CA,"green","Cluster A","MIRROR","b-green","Region A","topics revert to mirrors<br>lag drained to zero first"),
  box(*CB,"blue","Cluster B","ACTIVE","b-blue","Region B","mirror topics promoted<br>failover_type: PLANNED"),
  ('<line x1="1134" y1="515" x2="784" y2="515" stroke="#1E9E5A" stroke-width="3" marker-end="url(#ag)"/>', lbl(850,478,220,"link reversed: B to A","#1E9E5A")), pl_b)
a3=box(*CA,"gray","Cluster A","UNREACHABLE","b-gray","Region A","region outage")+'<div class="risk" style="left:110px;top:560px;width:640px">Unmirrored records: the lag at failure</div>'
files["state3"]=state("UNPLANNED FAILOVER","Cluster B takes writes without waiting for lag to drain. Records not yet mirrored stay behind on A.","B","private zone: region B endpoint IPs",
  a3, box(*CB,"blue","Cluster B","ACTIVE","b-blue","Region B","mirror topics promoted, lag not drained<br>failover_type: UNPLANNED<br>pair phase: READY_TO_RESTORE"),
  ('<line x1="784" y1="515" x2="1134" y2="515" stroke="#9AA3B2" stroke-width="2" stroke-dasharray="8 6" marker-end="url(#ax)"/>', lbl(890,478,140,"link stopped","#9AA3B2")),
  ('<line x1="430" y1="237" x2="430" y2="374" stroke="#9AA3B2" stroke-width="2" stroke-dasharray="8 6" marker-end="url(#ax)"/>', lbl(370,298,120,"no route","#9AA3B2"))+pl_b if False else
  ('<line x1="430" y1="237" x2="430" y2="374" stroke="#9AA3B2" stroke-width="2" stroke-dasharray="8 6" marker-end="url(#ax)"/>'+pl_b[0], lbl(370,298,120,"no route","#9AA3B2")+pl_b[1]))
# state4: three panels
W,H=1920,700; body=""; svg=""
panels=[("1. RECOVER","Copy unmirrored records off A first.",
   box(60,85,540,175,"amber","Cluster A","READ WINDOW","b-amber","Old primary, back online","read through its own bootstrap<br>allow-listed by Support"),
   box(60,400,540,175,"blue","Cluster B","ACTIVE","b-blue","Active","dr.recovery.&lt;topic&gt;<br>holding topic, not live topics"),
   (330,262,330,394,"#D98E04","aa","recovery consumer copies lag",False)),
  ("2. RESTORE","Pair returns to READY_TO_FAILOVER.",
   box(690,85,540,175,"green","Cluster A","MIRROR","b-green","Becomes a mirror again","unmirrored records truncated<br>permanent"),
   box(690,400,540,175,"blue","Cluster B","ACTIVE","b-blue","Active","failover_type: RESTORE"),
   (960,394,960,262,"#1E9E5A","ag","link mirrors B to A",False)),
  ("3. FAIL BACK","Planned, so designed not to lose data.",
   box(1320,85,540,175,"blue","Cluster A","ACTIVE","b-blue","Active again","failover_type: PLANNED<br>active_member: primary"),
   box(1320,400,540,175,"green","Cluster B","MIRROR","b-green","Mirror again","topics revert to mirrors"),
   (1590,262,1590,394,"#1E9E5A","ag","link mirrors A to B",False))]
for i,(t,f,ba,bb,(x1,y1,x2,y2,c,m,l,_)) in enumerate(panels):
    zx=30+i*630
    body+=f'<div class="zone" style="left:{zx}px;top:20px;width:600px;height:660px"><div class="cap">{t}</div><div class="foot">{f}</div></div>'+ba+bb
    svg+=f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" stroke-width="2.5" marker-end="url(#{m})"/>'
    body+=lbl(x1-170,312,340,l,c)
files["state4"]=page(W,H,body,svg)
for k,v in files.items():
    open(os.path.join(D,k+".html"),"w").write(v)
print(" ".join(files))
