// Standalone Home Assistant dashboard module. All protocol integers are big-endian.
const epoch = Date.UTC(2000, 0, 1) / 1000;
const addr = /^(?:[0-9a-f]{2}:){7}[0-9a-f]{2}$/i;
function integer(x, min, max, name) {
  if (x === '' || x == null || !Number.isInteger(Number(x)) || +x < min || +x > max)
    throw Error(name + ' (' + min + '–' + max + ')');
  return +x;
}
// Use finite lists instead of the platform time picker's wrapping wheels.
function mountTimePicker(input) {
  const group=document.createElement('div');
  group.setAttribute('role','group');group.setAttribute('aria-label','Valve local time');
  group.style.cssText='display:flex;align-items:center;gap:4px;min-width:0';
  const parts=[['Hour',24],['Minute',60]].map(([label,count])=>{
    const select=document.createElement('select');
    select.setAttribute('aria-label',label);
    select.style.cssText='flex:1;min-width:0;width:0';
    for(let i=0;i<count;i++){
      const value=String(i).padStart(2,'0');select.add(new Option(value,value));
    }
    select.onkeydown=e=>{
      if((e.key==='ArrowUp'&&select.selectedIndex===0)||
         (e.key==='ArrowDown'&&select.selectedIndex===count-1))e.preventDefault();
    };
    return select;
  });
  group.append(parts[0],document.createTextNode(':'),parts[1]);input.after(group);
  const sync=()=>{const [hour,minute]=input.value.split(':');parts[0].value=hour;parts[1].value=minute;};
  for(const part of parts)part.onchange=()=>{
    input.value=parts.map(x=>x.value).join(':');
    input.dispatchEvent(new Event('change',{bubbles:true}));
  };
  sync();return sync;
}
export function encode(p, now = Date.now()) {
  const b = new DataView(new ArrayBuffer(28));
  const n = (key, min, max) => integer(p[key], min, max, key);
  b.setUint8(0,n('slot',0,5)); b.setUint8(1,n('enabled',0,1));
  const r=n('repeat',0,3), m=n('mode',0,2);
  b.setUint8(2,r); b.setUint8(3,r===2?n('days',1,30):r===3?n('mask',1,127):0);
  const date=new Date(p.date+'T00:00:00Z');
  if (!Number.isFinite(+date) || date.toISOString().slice(0,10)!==p.date) throw Error('Date');
  b.setUint32(4,integer(+date/1000-epoch,0,0xffffffff,'Date'));
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(p.time)) throw Error('Time');
  b.setUint8(8,m); b.setUint32(9,Number(p.time.slice(0,2))*3600+Number(p.time.slice(3))*60);
  if (m!==1) b.setUint16(13,n('total',1,719));
  if (m===2) {
    const on=n('on',1,60), off=n('off',1,60);
    if(on+off>+p.total) throw Error('Water + pause exceeds total');
    b.setUint16(15,on); b.setUint16(17,off);
  }
  b.setUint8(19,m===1?n('unit',0,2):1);
  if (m===1) { b.setUint16(20,n('amount',1,10000)); b.setUint16(22,n('limit',1,60)); }
  b.setUint32(24,integer(Math.floor(now/1000)-epoch,0,0xffffffff,'Timestamp'));
  return Array.from(new Uint8Array(b.buffer));
}
export function command(ieee, ep, p, remove=false) {
  if(!addr.test(ieee)) throw Error('IEEE');
  return {ieee, endpoint_id:integer(ep,1,2,'Endpoint'), cluster_id:0xfc11, cluster_type:'in',
    command_type:'server', command:remove?7:6, params:remove?{index:integer(p.slot,0,5,'Slot')}:{payload:encode(p)}};
}
export function decode(bytes) {
  if(!Array.isArray(bytes)||bytes.length!==28||bytes.some(x=>!Number.isInteger(x)||x<0||x>255)) throw Error('Payload');
  const b=new DataView(Uint8Array.from(bytes).buffer), r=bytes[2], sec=b.getUint32(9);
  if(sec>=86400||sec%60||b.getUint32(4)%86400) throw Error('Unsupported time precision');
  const p={slot:bytes[0],enabled:bytes[1],repeat:r,days:r===2?bytes[3]:1,mask:r===3?bytes[3]:0,
    date:new Date((epoch+b.getUint32(4))*1000).toISOString().slice(0,10),
    time:[Math.floor(sec/3600),Math.floor(sec%3600/60)].map(x=>String(x).padStart(2,'0')).join(':'),
    mode:bytes[8],total:b.getUint16(13),on:b.getUint16(15),off:b.getUint16(17),unit:bytes[19],
    amount:b.getUint16(20),limit:b.getUint16(22)};
  encode(p); return p;
}
const profiles=new Map([
  ...['SWV-ZF2','SWV-ZF2E','SWV-ZF2U'].map(m=>[m,{outlets:2,volume:true}]),
  ...['SWV-ZFE','SWV-ZFU'].map(m=>[m,{outlets:1,volume:true}]),
  ...['SWV-ZNE','SWV-ZNU'].map(m=>[m,{outlets:1,volume:false}])
]);
export function valveProfile(model){return profiles.get(model?.trim().toUpperCase());}
export function validateTarget(profile,ep,plan){
  integer(ep,1,profile.outlets,'Endpoint');
  if(plan && !profile.volume && +plan.mode===1)throw Error('Select duration or intermittent watering for this valve.');
}
export function outletCount(model){
  if(valveProfile(model))return valveProfile(model).outlets;
  return /^SWV-Z[FN]2/i.test(model??'')?2:1;
}
export function reportKey(ep,slot){return ep+':'+slot;}
export function valveChoices(devices) {
  return devices.flatMap(d => {
    const ieee = d.identifiers?.find(([domain,id]) => domain === 'zha' && addr.test(id))?.[1];
    if (!ieee || !/^swv(?:-|$)/i.test(d.model ?? '') || !/^sonoff$/i.test(d.manufacturer ?? '')) return [];
    return [{ieee:ieee.toLowerCase(), name:d.name_by_user || d.name || d.model, model:d.model}];
  }).sort((a,b)=>a.name.localeCompare(b.name));
}

class ScheduleEditor extends HTMLElement {
  setConfig(config){this.config={...config};this.draw();}
  set hass(h){
    this.h=h;
    if(this.connection===h.connection)return;
    this.connection=h.connection;
    this.fetchDevices();
  }
  async fetchDevices(){
    const conn=this.connection;
    this.items=null; this.failed=false; this.draw();
    try {
      const rows=await conn.sendMessagePromise({type:'config/device_registry/list'});
      if(this.connection!==conn)return;
      this.items=valveChoices(rows);
    } catch { if(this.connection!==conn)return; this.failed=true; }
    this.draw();
  }
  change(next){
    this.config={...this.config,...next};
    this.dispatchEvent(new CustomEvent('config-changed',{detail:{config:this.config},bubbles:true,composed:true}));
    this.draw();
  }
  draw(){
    if(!this.config||!this.h)return;
    const root=this.shadowRoot??this.attachShadow({mode:'open'});
    root.replaceChildren();
    const field=(label,options,value,handler)=>{
      const l=document.createElement('label'), s=document.createElement('select');
      l.textContent=label+' ';l.style.cssText='display:block;margin:12px 0';
      for(const [v,n] of options)s.add(new Option(n,v));
      s.value=value;s.onchange=()=>handler(s.value);l.append(s);root.append(l);
    };
    const current=this.config.ieee?.toLowerCase()??'';
    const opts=[['','Choose a valve']];
    for(const v of this.items??[])opts.push([v.ieee,v.name+' · '+v.ieee.slice(-5)]);
    if(current&&!opts.some(([v])=>v===current))opts.push([current,current]);
    field('Device',opts,current,ieee=>{
      const valve=this.items?.find(v=>v.ieee===ieee);
      this.change({ieee,endpoint:1,outlets:outletCount(valve?.model),model:valve?.model});
    });
    if(!this.items?.length){
      const p=document.createElement('p');
      p.textContent=this.failed?'Cannot read device registry.':this.items?'No paired SONOFF SWV valves found in ZHA.':'Loading devices…';
      root.append(p);
      if(this.failed||this.items){const b=document.createElement('button');b.textContent='Refresh';b.onclick=()=>this.fetchDevices();root.append(b);}
    }else if(current && !this.config.outlets){
      const v=this.items.find(x=>x.ieee===current);
      if(v && outletCount(v.model)===2){
        const b=document.createElement('button');b.textContent='Use both outlets';
        b.onclick=()=>this.change({outlets:2});root.append(b);
      }
    }
  }
}
if(!customElements.get('swv-schedule-editor'))customElements.define('swv-schedule-editor',ScheduleEditor);

class SingleOutletSchedule extends HTMLElement {
  static getConfigElement(){return document.createElement('swv-schedule-editor');}
  static getStubConfig(){return {type:'custom:swv-schedule',endpoint:1};}
  setConfig(c) {
    if(c.ieee && !addr.test(c.ieee)) throw Error('Invalid valve IEEE address');
    this.reports=new Map(); this.drafts=new Map(); this.ep=integer(c.endpoint??1,1,2,'Endpoint'); this.config={...c}; this.render(); this.listen();
  }
  set hass(h) { this.h=h; if (!this.shadowRoot && this.config) this.render(); this.listen(); }
  connectedCallback(){this.listen();}
  disconnectedCallback(){this.stopListening();}
  stopListening(){
    if(!this.subscribed)return;
    this.subId=(this.subId??0)+1;this.subscribed=false;this.unsub?.();this.unsub=null;
  }
  onScheduleEvent(key,plan){
    if(plan)this.reports.set(key,plan);
    else this.reports.delete(key);
    this.refreshReport?.();
  }
  async listen(){
    if(!this.isConnected||!this.h||!this.config?.ieee||this.subscribed)return;
    const id=this.subId??0;this.subscribed=true;
    try{
      const stop=await this.h.connection.subscribeEvents(({data:d})=>{
        if(id!==(this.subId??0)||!d||String(d.device_ieee).toLowerCase()!==this.config.ieee?.toLowerCase()||
           !(this.config.outlets===2?[1,2]:[this.ep]).includes(d.endpoint_id)||d.cluster_id!==0xfc11)return;
        // A malformed event must not erase a previously valid slot.
        let slot,plan=null,payload=null;
        try{
          if(d.command==='swv_schedule_report'){
            payload=d.args.payload;plan=decode(payload);slot=plan.slot;
          }else if(d.command==='swv_schedule_removed'){
            slot=integer(d.args.index,0,5,'Slot');
          }else return;
        }catch{return;}
        this.onScheduleEvent(reportKey(d.endpoint_id,slot),plan,payload);
      },'zha_event');
      if(id!==(this.subId??0))stop();else this.unsub=stop;
    }catch{if(id===(this.subId??0))this.subscribed=false;}
  }
  render() {
    if (!this.h || !this.config) return;
    const root=this.shadowRoot??this.attachShadow({mode:'open'}), c=this.config;
    if(!c.ieee){root.textContent='Select a water valve in the card editor.';return;}
    const field=(key,label,control)=>'<label data-field="'+key+'">'+label+control+'</label>';
    const select=(key,label,items,sel=0)=>field(key,label,'<select name="'+key+'">'+items.map((x,i)=>'<option value="'+i+'" '+(i===sel?'selected':'')+'>'+x+'</option>').join('')+'</select>');
    const num=(k,label,min,max,v)=>field(k,label,'<input type="number" required name="'+k+'" min="'+min+'" max="'+max+'" value="'+v+'">');
    const dayNames='Sun Mon Tue Wed Thu Fri Sat'.split(' ');
    root.innerHTML='<style>:host{display:block}ha-card{padding:18px}h2{margin:0}p,small{color:var(--secondary-text-color)}fieldset{border:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px}label{display:grid;gap:4px}input,select,button{font:inherit;color:var(--primary-text-color);background:var(--card-background-color);border:1px solid var(--divider-color,#aaa);border-radius:6px;padding:7px}[hidden]{display:none!important}.week{display:flex;gap:8px;flex-wrap:wrap}button{margin:12px 8px 0 0;cursor:pointer}output{display:block;margin-top:8px}</style><ha-card><h2>'+'Watering schedule'+'</h2><small>'+c.ieee+' · EP '+this.ep+'</small><p>'+'Local draft · No complete device snapshot. Sending replaces the selected slot.'+'</p><form><fieldset>'+
      select('slot','Plan slot',[1,2,3,4,5,6])+select('enabled','Plan status',['Disabled','Enabled'],1)+
      field('date','Effective date','<input required type="date" name="date">')+'<div data-field="time">Valve local time<input type="hidden" name="time" value="07:00"></div>'+
      select('repeat','Repeat',['Odd dates','Even dates','Every N days','Weekdays'],3)+num('days','N days',1,30,1)+
      select('mode','Irrigation',['Duration','Volume','Intermittent'])+num('total','Total (min)',1,719,10)+num('on','Water (min)',1,60,2)+num('off','Pause (min)',1,60,1)+
      select('unit','Volume unit',['US gallon','Liter','Imperial gallon'],1)+num('amount','Volume',1,10000,1)+num('limit','Failsafe (min)',1,60,5)+'</fieldset><p class="week">'+dayNames.map((s,i)=>'<label><input type="checkbox" value="'+(1<<i)+'">'+s+'</label>').join('')+'</p><button type="button" class="load" disabled>'+'Load last report'+'</button><button type="submit">'+'Send plan'+'</button><button type="button">'+'Remove slot'+'</button><output role="status"></output></form></ha-card>';
    const f=root.querySelector('form'), e=f.elements, out=f.querySelector('output');
    const syncTime=mountTimePicker(e.time);
    e.date.value=new Intl.DateTimeFormat('sv-SE',{timeZone:this.h.config.time_zone}).format(new Date());
    if(c.outlets===2){
      const bar=document.createElement('div');
      for(const ep of [1,2]){
        const b=document.createElement('button');b.type='button';b.textContent='Outlet '+ep;
        b.setAttribute('aria-pressed',String(ep===this.ep));b.disabled=ep===this.ep;
        b.onclick=()=>{
          if(this.pending)return;
          this.drafts.set(this.ep,Array.from(f.querySelectorAll('input,select')).map(x=>[x.value,x.checked]));
          this.ep=ep;this.render();
        };
        bar.append(b);
      }
      root.querySelector('h2').after(bar);
      const draft=this.drafts.get(this.ep);
      if(draft)Array.from(f.querySelectorAll('input,select')).forEach((x,i)=>{
        x.value=draft[i][0];if(x.type==='checkbox')x.checked=draft[i][1];
      });
    }
    function update(){
      syncTime();
      const m=+e.mode.value,r=+e.repeat.value;
      for(const [key,visible] of Object.entries({days:r===2,total:m!==1,on:m===2,off:m===2,amount:m===1,unit:m===1,limit:m===1})){
        e[key].disabled=!visible; e[key].parentElement.hidden=!visible;
      }
      f.querySelector('.week').hidden=r!==3;
    }
    const load=f.querySelector('.load');
    this.refreshReport=()=>{load.disabled=!this.reports.has(reportKey(this.ep,+e.slot.value));};
    load.onclick=()=>{
      const p=this.reports.get(reportKey(this.ep,+e.slot.value)); if(!p)return;
      for(const [k,v] of Object.entries(p))if(e[k])e[k].value=v;
      for(const box of f.querySelectorAll('[type=checkbox]'))box.checked=Boolean(p.mask & +box.value);
      update();out.textContent='Loaded last report into draft.';
    };
    f.onchange=()=>{update();this.refreshReport();out.textContent='';}; update();this.refreshReport();
    const send=async(remove)=>{
      if(this.pending)return;
      try{
        const p=Object.fromEntries(new FormData(f)); p.mask=[...f.querySelectorAll(':checked[type=checkbox]')].reduce((a,b)=>a|+b.value,0);
        const msg=command(c.ieee,this.ep,p,remove);
        if(!window.confirm((remove?'Remove plan?':'Replace plan?')+' '+c.ieee+' · EP '+this.ep+' · '+'Slot '+(+p.slot+1)))return;
        this.pending=true; f.inert=true; out.textContent='Sending…';
        await this.h.callService('zha','issue_zigbee_cluster_command',msg);
        out.textContent='Request sent. Device state unconfirmed.';
      }catch(err){out.textContent='Check request: '+err.message;}
      finally{this.pending=false;f.inert=false;}
    };
    f.onsubmit=ev=>{ev.preventDefault();send(false);}; f.querySelector('button:last-of-type').onclick=()=>send(true);
  }
}
// Without a server cache we only know commands sent here and events observed
// while connected. Keep at most six records per outlet, isolated by HA user.
class BrowserSchedules {
  constructor(ieee,user,outlets){
    this.prefix='swv-schedule:v1:'+user+':'+ieee.toLowerCase()+':';
    this.attributes={slots:{}};
    for(let ep=1;ep<=outlets;ep++)for(let slot=0;slot<6;slot++){
      const key=reportKey(ep,slot);
      try{
        const row=JSON.parse(window.localStorage.getItem(this.prefix+key));
        if(!row||!['reported','sent'].includes(row.latest))continue;
        const payload=row[row.latest].payload;
        if(payload!==null&&decode(payload).slot!==slot)continue;
        this.attributes.slots[key]=row;
      }catch{} // Private browsing or a damaged record must not block editing.
    }
  }
  record(key,source,payload,name){
    const row={name:payload===null?'':name??this.attributes.slots[key]?.name??'',
      latest:source,[source]:{payload}};
    this.attributes.slots[key]=row;
    try{window.localStorage.setItem(this.prefix+key,JSON.stringify(row));}
    catch{this.memoryOnly=true;}
  }
}

class SwvSchedule extends SingleOutletSchedule {
  getGridOptions() { return {columns:'full',rows:'auto'}; }

  connectedCallback(){
    super.connectedCallback();
    // HA can set hass before insertion. Only after attachment is the picker host known.
    if(this.config&&!this.config.ieee&&this.h)this.render();
  }

  setConfig(config) {
    this.stopListening();
    this.local=null;
    const profile=valveProfile(config.model);
    this.profile=profile??{outlets:config.outlets,volume:true};
    this.modern=!config.ieee||Boolean(profile)||(!config.model && config.outlets===2);
    if(profile)config={...config,outlets:profile.outlets,endpoint:profile.outlets===1?1:config.endpoint};
    if(!this.modern){super.setConfig(config);return;}
    if (config.ieee && !addr.test(config.ieee))
      throw Error('Invalid water valve configuration');
    this.config={...config}; this.ep=integer(config.endpoint??1,1,2,'Endpoint');
    this.selected=null; this.day=null; this.week=0; this.staged=new Map(); this.drafts=new Map(); this.cacheState=null; if(this.h)this.hass=this.h; this.render();
  }
  set hass(hass) {
    if(!this.config?.model && this.config?.ieee && hass.devices){
      const address=this.config.ieee.toLowerCase();
      const device=valveChoices(Object.values(hass.devices)).find(d=>d.ieee===address);
      if(device){this.h=hass;this.setConfig({...this.config,model:device.model});return;}
    }
    if(!this.modern){super.hass=hass;return;}
    if(this.h?.connection!==hass.connection)this.stopListening();
    this.h=hass;
    if(!this.config)return;
    // The picker has no target. Never attach it to a service or a valve's history.
    if(!this.config.ieee){
      this.sendDomain=null;this.available=false;
      if(!this.shadowRoot)this.render();
      return;
    }
    const suffix=this.config.ieee.replaceAll(':','').toLowerCase();
    const builtIn=hass.states?.['sensor.swv_valve_schedule_'+suffix];
    const legacy=hass.states?.['sensor.swv_schedule_'+suffix];
    const supportsBuiltIn=!this.config.model||this.config.model.trim().toUpperCase()==='SWV-ZF2';
    // During HA startup a valve's sensor can precede service registration.
    // Keep its history visible and wait for the matching service before writing.
    let domain=null;
    if(builtIn)domain='swv_valve_schedule';
    else if(hass.services?.swv_schedule_cache?.send)domain='swv_schedule_cache';
    else if(supportsBuiltIn&&hass.services?.swv_valve_schedule?.send)domain='swv_valve_schedule';
    else if(legacy)domain='swv_schedule_cache';
    const user=hass.user?.id??'';
    if(!domain&&suffix&&(!this.local||this.localUser!==user)){
      this.localUser=user;
      this.local=new BrowserSchedules(this.config.ieee,user,this.profile.outlets);
    }
    const state=domain==='swv_valve_schedule'?builtIn:domain?legacy:this.local;
    const available=domain?Boolean(hass.services?.[domain]?.send):Boolean(hass.services?.zha?.issue_zigbee_cluster_command);
    // Monthly factors change independently of the plan sensor.
    const factors=Object.values(state?.attributes?.months??{}).map(id=>hass.states?.[id]?.state);
    const changed=this.cacheState!==state || this.available!==available || this.sendDomain!==domain ||
      factors.some((v,i)=>v!==this.monthlyFactors?.[i]);
    this.monthlyFactors=factors;
    this.sendDomain=domain; this.cacheState=state; this.available=available;
    if(domain)this.stopListening();else this.listen();
    if(!this.shadowRoot)this.render();
    else if(changed){this.updateList?.();this.refreshSeason?.();}
  }
  listen(){
    if(!this.modern||(!this.sendDomain&&this.local))return super.listen();
  }
  onScheduleEvent(key,plan,payload){
    if(!this.modern)return super.onScheduleEvent(key,plan,payload);
    if(this.sendDomain||!this.local)return;
    this.local.record(key,'reported',payload);
    this.updateList?.();
  }
  async sendPlan(endpoint,slot,p){
    const ieee=this.config.ieee;
    validateTarget(this.profile,endpoint,p);
    const msg=command(ieee,endpoint,{...p,slot},!p);
    if(this.sendDomain){
      const data={ieee,endpoint,slot};
      if(p){data.payload=msg.params.payload;data.name=p.name??'';}
      return this.h.callService(this.sendDomain,'send',data);
    }
    const local=this.local, key=reportKey(endpoint,slot), before=local.attributes.slots[key];
    await this.h.callService('zha','issue_zigbee_cluster_command',msg);
    // A device report can arrive before the service returns. Keep that report.
    const current=local.attributes.slots[key];
    if(current===before)local.record(key,'sent',msg.params.payload??null,p?.name);
    else if(p&&current.reported?.payload?.every((v,i)=>v===msg.params.payload[i]))
      local.record(key,'reported',current.reported.payload,p.name);
  }
  render() {
    if(!this.modern){super.render();return;}
    if(!this.h||!this.config)return;
    const root=this.shadowRoot??this.attachShadow({mode:'open'}), c=this.config;
    root.replaceChildren(); this.updateList=null; this.refreshSeason=null;
    const node=(tag,text)=>{const x=document.createElement(tag);if(text!=null)x.textContent=text;return x;};
    // The picker and a saved unbound card share the same stub. Dashboard edit mode
    // also sets "preview", so only show sample data inside the actual picker.
    const preview=!c.ieee&&this.getRootNode?.().host?.localName==='hui-card-picker';
    if(!c.ieee&&!preview){
      const zh=/^zh/i.test(this.h.language??this.h.locale?.language??'');
      const card=node('ha-card'),notice=node('section');
      notice.setAttribute('role','status');
      notice.append(node('h3',zh?'尚未选择水阀设备':'No water valve selected'),
        node('p',zh?'点击仪表盘右上角的铅笔，编辑这张卡片。在「设备（Device）」中选择水阀，点击「保存」，再点击「完成」。':
          'Click the dashboard pencil and edit this card. Choose a water valve under Device, then click Save and Done.'),
        node('small',zh?'选择设备后才能查看和编辑灌溉日程。':'Select a device to view and edit watering plans.'));
      card.append(node('h2',zh?'灌溉日程':'Watering schedule'),notice);
      root.append(node('style',`
        :host{display:block}ha-card{display:block;padding:18px;color:#e9f4f2;background:#192626;border:1px solid #344747;border-radius:16px}
        h2{font-size:1.3em;margin:0 0 14px}section{border-inline-start:4px solid #ffca82;padding:12px 14px;background:#2d3029;border-radius:6px}
        h3{font-size:1.1em;color:#ffca82;margin:0}p{line-height:1.6;margin:8px 0}small{color:#c0cdca;line-height:1.5}
      `),card);
      return;
    }
    // Example plans stay inside this render and never enter the draft or report maps.
    const examples=preview?[
      {enabled:1,repeat:3,mask:42,date:'2000-01-01',time:'06:30',mode:0,total:45,name:'Morning'},
      {enabled:1,repeat:3,mask:85,date:'2000-01-01',time:'18:00',mode:2,total:60,name:'Evening'}
    ]:null;
    const style=node('style',':host{display:block}ha-card{display:block;padding:16px}h2{margin:0 0 8px}.tabs,.actions,.week{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0}.slots{display:grid;gap:5px}.slots button{text-align:start}button,select,input{font:inherit;color:var(--primary-text-color);background:var(--card-background-color);border:1px solid var(--divider-color,#999);border-radius:6px;padding:7px}button{cursor:pointer}button:disabled{opacity:.6}.fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px}.fields label{display:grid;gap:4px}[hidden]{display:none!important}output{display:block;margin-top:8px}');
    const card=node('ha-card'), tabs=node('div'), list=node('div'), warning=node('p'), panel=node('section'), status=node('output');
    tabs.className='tabs';list.className='slots';status.setAttribute('role','status');
    card.append(node('h2','Watering schedule'),tabs,warning,list,panel,status);root.append(style,card);
    const dayNames='Sun Mon Tue Wed Thu Fri Sat'.split(' ');
    const fieldNames={date:'Effective date',time:'Valve local time',total:'Total (min)',on:'Water (min)',off:'Pause (min)',days:'N days',amount:'Volume',limit:'Failsafe (min)'};
    const repeatNames=['Odd dates','Even dates','Every N days','Weekdays'];
    const modeNames=['Duration','Volume','Intermittent'];
    const button=(label,action)=>{const b=node('button',label);b.type='button';b.onclick=action;return b;};
    const record=(slot,ep=this.ep)=>this.cacheState?.attributes?.slots?.[reportKey(ep,slot)];
    const decoded=new WeakMap();
    const effective=(slot,ep=this.ep)=>{
      if(preview)return examples[slot];
      const key=reportKey(ep,slot);
      if(this.staged.has(key))return this.staged.get(key);
      const row=record(slot,ep),payload=row?.[row.latest]?.payload;
      if(!Array.isArray(payload))return null;
      // The weekly preview and overlap checks share the same immutable report.
      if(!decoded.has(payload)){
        try{decoded.set(payload,decode(payload));}catch{decoded.set(payload,null);}
      }
      const plan=decoded.get(payload);
      return plan?{...plan,name:row.name??''}:null;
    };
    const today=new Intl.DateTimeFormat('sv-SE',{timeZone:this.h.config.time_zone}).format(new Date());
    const dayMs=86400000,now=new Date(today+'T00:00:00Z');
    const occurs=(p,ms)=>{
      if(!p||!+p.enabled)return false;
      const delta=(ms-Date.parse(p.date+'T00:00:00Z'))/dayMs, d=new Date(ms);
      if(delta<0)return false;
      return [+p.repeat===0&&d.getUTCDate()%2===1,+p.repeat===1&&d.getUTCDate()%2===0,
        +p.repeat===2&&delta%Number(p.days)===0,+p.repeat===3&&Boolean(p.mask&(1<<d.getUTCDay()))].some(Boolean);
    };
    const monthNames='january february march april may june july august september october november december'.split(' ');
    const factor=ms=>{
      const entity=this.cacheState?.attributes?.months?.[monthNames[new Date(ms).getUTCMonth()]];
      const raw=this.h.states?.[entity]?.state;
      return raw!=null && raw!=='' && Number.isFinite(+raw) && +raw>=0 ? +raw/10 : null;
    };
    const blocks=(p,ms,point=true)=>{
      if(!p)return [];
      const start=Number(p.time.slice(0,2))*60+Number(p.time.slice(-2));
      const length=d=>+p.mode===1?(point?1:+p.limit):Math.round(+p.total*(factor(ms+d*dayMs)??1));
      return [-1,0].filter(d=>occurs(p,ms+d*dayMs)).map(d=>[Math.max(0,start+1440*d),Math.min(1440,start+1440*d+length(d))]).filter(([a,b])=>b>a);
    };
    const busy=()=>Boolean(this.pending);
    const showEditor=slot=>{if(busy())return;this.selected=slot;this.render();};
    const outletLabel=node('label','Water outlet'), outletSelect=node('select');
    outletLabel.className='outlet-picker';outletSelect.name='outlet';
    for(const ep of [1,2]){
      const option=node('option','Outlet '+ep);option.value=String(ep);outletSelect.append(option);
    }
    outletSelect.value=String(this.ep);
    outletSelect.onchange=()=>{
      if(busy()){outletSelect.value=String(this.ep);return;}
      this.ep=Number(outletSelect.value);this.selected=null;this.render();
    };
    if(!preview&&c.outlets===2){outletLabel.append(outletSelect);tabs.append(outletLabel);}
    style.textContent+='ha-card{--mint:#79e4ce;background:#192626;color:#e9f4f2;border:1px solid #344747;border-radius:16px;color-scheme:dark}button,select,input{background:#213332;color:#e9f4f2;border-color:#49615e}button[aria-pressed=true],button.primary{background:var(--mint);color:#102521}.timeline{display:grid;gap:3px}.day{display:grid;grid-template-columns:4em 1fr;align-items:center;width:100%;text-align:left}.track{position:relative;display:block;height:14px;background:repeating-linear-gradient(90deg,#314644 0,#314644 calc(25% - 1px),#54716c 25%);border-radius:4px}.mark{position:absolute;height:100%;min-width:3px;border-radius:3px}.axis{display:flex;justify-content:space-between;margin-left:5em;font-size:.75em}.row{display:flex;flex-wrap:wrap;align-items:center;gap:5px;border-bottom:1px solid #344747;padding:6px 0}.outlet-picker{display:inline-flex;align-items:center;gap:10px;font-weight:600}.outlet-picker select{min-width:8em}.plan-info{display:flex;flex:1 1 15em;flex-wrap:wrap;align-items:baseline;gap:4px 10px;min-width:0;overflow-wrap:anywhere}.plan-info strong{font-variant-numeric:tabular-nums}.plan-info small{color:#b6c9c7}.plan-actions{display:flex;gap:4px;margin-left:auto}.row{padding:10px 0}.plan-toolbar{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap}.plan-toolbar h3{margin:0}.nav{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap}';
    style.textContent+=`
      :host{container-type:inline-size;min-width:0}
      ha-card{box-sizing:border-box;width:100%;min-width:0}
      .track,.fields label{min-width:0}
      .fields input,.fields select{box-sizing:border-box;width:100%;min-width:0}
      .plan-footer{align-items:center;justify-content:space-between}
      .save-actions{flex:none;width:max-content;max-width:100%;margin-inline-start:auto;display:flex;flex-wrap:nowrap;justify-content:flex-end;gap:6px}
      @container (min-width:680px){
        ha-card{padding:22px 26px}
        ha-card>h2{display:inline-block;margin:0}
        .tabs{float:right;margin:0}
        ha-card>section:first-of-type{clear:both;padding-top:16px}
        .nav{justify-content:flex-end;margin-bottom:8px}
        .nav h3{margin-right:auto}
        .day{min-height:42px;grid-template-columns:3.5em minmax(0,1fr);border-color:transparent;background:transparent}
        .day:hover,.day[aria-pressed=true]{background:#314644;color:#e9f4f2}
        .axis{margin-bottom:12px}
        .plan-toolbar{margin-top:14px}
        .row{padding:14px 0}
      }
    `;
    if(preview){
      style.textContent+='.day{padding:6px 0}.nav h3{margin:4px 0}.row{padding:8px 0}.plan-info{gap:2px 10px}.plan-info small{flex-basis:100%}';
      tabs.hidden=true;
    }
    const calendar=node('section'), toolbar=node('div'), footer=node('div');toolbar.className='actions';footer.className='actions plan-footer';
    card.insertBefore(calendar,list);card.insertBefore(toolbar,list);card.append(footer);
    const jump=(slot,p)=>{
      if(this.pending)return;
      if(p)this.drafts.set(reportKey(this.ep,slot),{...p,slot});
      showEditor(slot);
    };
    const allocate=()=>{
      const candidates=[0,1,2,3,4,5].filter(i=>!this.staged.has(reportKey(this.ep,i))&&!record(i)?.[record(i)?.latest]?.payload);
      return candidates.find(i=>record(i)?.latest==='reported')??candidates[0];
    };
    this.updateList=()=>{
      const monday=+now-((now.getUTCDay()+6)%7)*dayMs+this.week*7*dayMs;
      warning.hidden=Boolean(this.sendDomain&&this.available);
      warning.textContent=preview?'Preview only. Select a water valve in the card editor.':this.sendDomain?'Waiting for the HA schedule service.':
        !this.available?'ZHA schedule commands are unavailable. Check the valve device handler.':
        this.local?.memoryOnly?'Browser storage unavailable. Plans are remembered only while this card is open.':
        'Local history on this browser. Unknown slots may contain plans.';
      calendar.replaceChildren();toolbar.replaceChildren();footer.replaceChildren();list.replaceChildren();
      const nav=node('div');nav.className='nav';
      nav.append(node('h3','Weekly watering'));
      if(!preview)nav.append(button('‹',()=>{this.week--;this.updateList();}),
        node('small',new Date(monday).toISOString().slice(0,10)+' – '+new Date(monday+6*dayMs).toISOString().slice(5,10)),
        button('›',()=>{this.week++;this.updateList();}));
      calendar.append(nav);
      for(let day=0;day<7;day++){
        const ms=monday+day*dayMs,track=node('span');track.className='track';
        const row=preview?node('div'):button('',()=>{this.day=day;this.updateList();});row.className='day';
        if(!preview)row.setAttribute('aria-pressed',String(this.day===day));
        row.append(node('span',dayNames[(day+1)%7]),track);
        for(let i=0;i<6;i++){const p=effective(i);for(const [begin,end] of blocks(p,ms)){
          const mark=node('span');mark.className='mark';mark.style.cssText='left:'+begin/14.4+'%;width:'+(end-begin)/14.4+'%;background:'+['#79e4ce','#b9a5ff','#ffca82'][p.mode];mark.title=p.time+' '+(p.name||'');track.append(mark);
        }}calendar.append(row);
      }
      const axis=node('div');axis.className='axis';for(const h of ['00','06','12','18','24'])axis.append(node('span',h+':00'));calendar.append(axis);
      if(!preview){
        calendar.append(node('small','Mint: duration · Purple: volume start · Amber: intermittent window'));
        const add=button('New plan',()=>{const i=allocate();if(i!==undefined)jump(i);});add.disabled=allocate()===undefined;add.className='primary';
        toolbar.className='plan-toolbar';
        const dateLabel=this.day==null?'Watering plans':dayNames[(this.day+1)%7]+' · '+new Date(monday+this.day*dayMs).toISOString().slice(5,10);
        toolbar.append(node('h3',dateLabel),button('All plans',()=>{this.day=null;this.updateList();}),add);
      }
      const plans=[];
      for(let i=0;i<6;i++){
        const key=reportKey(this.ep,i), staged=this.staged.has(key), entry=record(i);
        let p=effective(i);
        const removing=staged&&!p;
        if(removing && entry?.[entry.latest]?.payload){
          try{p={...decode(entry[entry.latest].payload),name:entry.name};}catch{}
        }
        if(!p && !removing && !entry?.[entry.latest]?.payload)continue;
        if(this.day!=null&&!blocks(p,monday+this.day*dayMs).length)continue;
        plans.push({i,p,staged,removing,entry});
      }
      plans.sort((a,b)=>(a.p?.time??'~').localeCompare(b.p?.time??'~')||a.i-b.i);
      for(const {i,p,staged,removing,entry} of plans){
        const row=node('div'),info=node('div'),actions=node('div');
        row.className='row';info.className='plan-info';actions.className='plan-actions';
        if(p){
          const amount=+p.mode===1?p.amount+' '+['US gal','L','imp gal'][p.unit]:p.total+' min'+(+p.mode===2?' intermittent':'');
          const repeat=+p.repeat===3?(+p.mask===127?'Every day':[1,2,3,4,5,6,0].filter(d=>p.mask&(1<<d)).map(d=>dayNames[d]).join(', ')):
            +p.repeat===2?'Every '+p.days+' days':repeatNames[p.repeat];
          info.append(node('strong',p.time),node('span',[p.name,amount].filter(Boolean).join(' · ')),
            node('small',[repeat,+p.enabled?'Enabled':'Disabled',removing?'Pending removal':staged?'Draft':''].filter(Boolean).join(' · ')));
          if(preview){row.append(info);list.append(row);continue;}
          info.title=staged?'Unsaved changes':entry?.latest==='sent'?'Sent · unconfirmed':'Device report';
        }else info.append(node('span',removing?'Pending removal':'Unsupported plan'));
        actions.append(button('Edit',()=>jump(i)));
        if(p&&!removing){
          const copy=button('Copy',()=>{const target=allocate();if(target!==undefined)jump(target,p);});copy.disabled=allocate()===undefined;
          actions.append(copy,button('Delete',()=>{
            if(busy())return;
            const key=reportKey(this.ep,i);
            // Discard a new, unsent draft without deleting an unknown device slot.
            if(staged&&!entry?.[entry.latest]?.payload)this.staged.delete(key);
            else this.staged.set(key,null);
            this.drafts.delete(key);this.selected=null;this.render();
          }));
        }
        row.append(info,actions);list.append(row);
      }
      if(preview)return;
      if(!list.childElementCount)list.append(node('small',this.day==null?'No known plans for this outlet':'No cached plans on this day'));
      const discard=button('Discard changes',()=>{this.staged.clear();this.drafts.clear();this.selected=null;this.render();});
      const commit=button('Save changes',async()=>{
        if(busy()||!this.available||this.selected!=null)return;
        const staged=this.staged, entries=[...staged], domain=this.sendDomain, local=this.local;
        const targets=entries.map(([k])=>{const [ep,i]=k.split(':');return 'EP '+ep+' / '+'Slot '+(+i+1);}).join(', ');
        if(!window.confirm('Replace or remove these valve slots? Unknown slots may contain plans. '+targets))return;
        this.pending=true;card.inert=true;let count=0;
        try{
          for(const [key,p] of entries){
            if(staged!==this.staged||domain!==this.sendDomain||local!==this.local||!this.available)
              throw Error('Valve or schedule service changed. Review remaining changes.');
            const [endpoint,slot]=key.split(':').map(Number);
            await this.sendPlan(endpoint,slot,p);
            staged.delete(key);
            if(staged===this.staged)this.drafts.delete(key);
            count++;
          }
          status.textContent=domain?'Sent · awaiting device report':'Sent · unconfirmed';
        }catch(err){status.textContent=count+'/'+entries.length+' · '+err.message;}
        finally{this.pending=false;card.inert=false;this.updateList();}
      });commit.className='primary';commit.disabled=!this.available||!this.staged.size||this.selected!=null||busy();
      discard.disabled=!this.staged.size;const controls=node('div');controls.className='save-actions';controls.append(discard,commit);footer.append(node('small','Pending changes: '+this.staged.size),controls);
    };
    this.updateList();
    if(this.selected==null)return;
    const slot=this.selected, key=reportKey(this.ep,slot), entry=record(slot);
    let values={date:new Intl.DateTimeFormat('sv-SE',{timeZone:this.h.config.time_zone}).format(new Date()),
      time:'07:00',enabled:1,repeat:3,days:1,mask:0,mode:0,total:10,on:2,off:1,unit:1,amount:1,limit:5};
    const saved=entry?.[entry.latest]?.payload;
    if(saved){try{values={...values,...decode(saved)};}catch{status.textContent='Cannot edit this reported format.';return;}}
    values={...values,...effective(slot),...this.drafts.get(key),slot};
    panel.append(node('h3','Edit plan'));
    const form=node('form'),fields=node('div'), week=node('div'),actions=node('div');
    fields.className='fields';week.className='week';actions.className='actions';form.append(fields,week,actions);panel.append(form);
    const inputs={};
    const add=(name,label,input)=>{
      const wrap=node('label',label);input.name=name;input.value=String(values[name]);inputs[name]=input;wrap.append(input);fields.append(wrap);
    };
    const choice=(name,label,names)=>{const s=node('select');names.forEach((v,i)=>{if(name!=='mode'||i!==1||this.profile.volume)s.add(new Option(v,String(i)));});add(name,label,s);if(name==='mode')s.required=true;};
    const planName=node('input');planName.maxLength=30;values.name=values.name??'';add('name','Plan name',planName);
    choice('enabled','Plan status',['Disabled','Enabled']);
    const dateInput=node('input');dateInput.type='date';dateInput.required=true;add('date',fieldNames.date,dateInput);
    const timeField=node('div',fieldNames.time),timeInput=node('input');timeInput.type='hidden';
    timeField.style.cssText='display:grid;gap:4px';timeInput.name='time';timeInput.value=values.time;
    inputs.time=timeInput;timeField.append(timeInput);fields.append(timeField);mountTimePicker(timeInput);
    choice('repeat','Repeat',repeatNames);choice('mode','Irrigation',modeNames);
    choice('unit','Volume unit',['US gal','L','imp gal']);
    for(const [name,max] of Object.entries({days:30,total:719,on:60,off:60,amount:10000,limit:60})){
      const input=node('input');input.type='number';input.min=1;input.max=max;input.required=true;add(name,fieldNames[name],input);
    }
    const boxes=dayNames.map((name,i)=>{const l=node('label'),x=node('input');x.type='checkbox';x.checked=Boolean(values.mask&(1<<i));l.append(x,name);week.append(l);return x;});
    for(const [label,mask] of [['Workdays',62],['Weekend',65],['All week',127]]){
      week.append(button(label,()=>{boxes.forEach((x,i)=>x.checked=Boolean(mask&(1<<i)));this.drafts.set(key,snapshot());}));
    }
    const snapshot=()=>({...Object.fromEntries(Object.entries(inputs).map(([k,x])=>[k,x.value])),slot,mask:boxes.reduce((m,x,i)=>m|(x.checked?1<<i:0),0)});
    const season=node('small');fields.after(season);
    this.refreshSeason=()=>{
      const f=factor(Date.parse(inputs.date.value));season.textContent=f==null?'Monthly factor unknown · preview uses base duration':'Monthly factor '+Math.round(f*100)+'%';
    };
    const refreshFields=()=>{
      this.refreshSeason();
      const m=+inputs.mode.value;
      for(const [k,visible] of Object.entries({days:+inputs.repeat.value===2,total:m!==1,on:m===2,off:m===2,unit:m===1,amount:m===1,limit:m===1})){
        inputs[k].disabled=!visible;inputs[k].parentElement.hidden=!visible;
      }
      week.hidden=+inputs.repeat.value!==3;
    };
    inputs.date.max=new Date(Date.parse(today)+365*dayMs).toISOString().slice(0,10);inputs.date.min=values.date<today?values.date:today;
    form.oninput=form.onchange=()=>{refreshFields();this.drafts.set(key,snapshot());};refreshFields();
    const submit=()=>{
      const plan=snapshot();
      try{
        validateTarget(this.profile,this.ep,plan);
        encode(plan);
        if(+plan.enabled){
          const base=Math.max(Date.parse(plan.date),Date.parse(today));
          for(const ep of c.outlets===2?[1,2]:[this.ep]){
            for(let other=0;other<6;other++){
              if(ep===this.ep&&other===slot)continue;
              const q=effective(other,ep);if(!q)continue;
              for(let day=0;day<=365;day++){
                const ms=base+day*dayMs;
                if(blocks(plan,ms,false).some(([a,b])=>blocks(q,ms,false).some(([x,y])=>a<y&&x<b)))
                  throw Error('Overlaps with '+'EP '+ep+' / '+'Slot '+(other+1));
              }
            }
          }
        }
        this.staged.set(key,plan);this.drafts.delete(key);this.selected=null;this.render();
      }catch(err){status.textContent=err.message;}
    };
    const save=node('button','Apply to draft');save.type='submit';save.className='primary';
    actions.append(save,button('Cancel',()=>{this.drafts.delete(key);showEditor(null);}));
    form.onsubmit=e=>{e.preventDefault();submit();};
  }
}

if (!customElements.get('swv-schedule')) customElements.define('swv-schedule',SwvSchedule);
window.customCards=window.customCards||[];
window.customCards.push({type:'swv-schedule',name:'SWV Schedule',preview:true,description:'SONOFF watering schedule'});
