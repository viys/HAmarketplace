import assert from "node:assert/strict";
import { describe, it, test } from "node:test";

// Register the real card against a minimal DOM before loading its module.
class Element {
  children = [];
  style = {};
  append(...nodes) {
    for(const node of nodes){
      if(typeof node==='string')continue;
      node.parentElement=this; this.children.push(node);
    }
  }
  add(node){ this.append(node); }
  after(node){ this.parentElement.insertBefore(node,this.parentElement.children[this.parentElement.children.indexOf(this)+1]); }
  replaceChildren(...nodes) { this.children = nodes; }
  insertBefore(node, ref) { this.children.splice(this.children.indexOf(ref), 0, node); }
  setAttribute() {}
  attachShadow() { return this.shadowRoot = new Element(); }
  get childElementCount() { return this.children.length; }
  *walk() { yield this; for (const child of this.children) yield* child.walk(); }
}
globalThis.HTMLElement = Element;
globalThis.document = {createElement: () => new Element(), createTextNode: () => new Element()};
globalThis.Option = class extends Element {
  constructor(label,value){super();this.textContent=label;this.value=value;}
};
globalThis.window = {confirm:()=>true};
const registry = new Map();
globalThis.customElements = {get: k => registry.get(k), define: (k,v) => registry.set(k,v)};
const {
  encode, decode, command, valveProfile, validateTarget, outletCount, reportKey, valveChoices,
} = await import("../sonoff/swv-schedule.js");

describe("swv-schedule protocol helpers", () => {
  const plan = {
    slot: 0, enabled: 1, repeat: 3, days: 1, mask: 0b0011110, date: "2026-03-10",
    time: "07:30", mode: 0, total: 15, on: 2, off: 1, unit: 1, amount: 1, limit: 5,
  };

  it("round-trips a weekday duration plan", () => {
    const bytes = encode(plan, Date.UTC(2026, 2, 10, 12));
    assert.equal(bytes.length, 28);
    assert.deepEqual(decode(bytes), {
      slot: 0, enabled: 1, repeat: 3, days: 1, mask: 0b0011110, date: "2026-03-10",
      time: "07:30", mode: 0, total: 15, on: 0, off: 0, unit: 1, amount: 0, limit: 0,
    });
  });

  it("encodes volume and intermittent modes", () => {
    const volume = encode({ ...plan, mode: 1, amount: 25, limit: 12, unit: 0 }, Date.UTC(2026, 2, 10));
    assert.equal(volume[8], 1);
    assert.equal(volume[19], 0);
    const intermittent = encode({ ...plan, mode: 2, total: 20, on: 5, off: 5 }, Date.UTC(2026, 2, 10));
    assert.equal(intermittent[8], 2);
    assert.throws(() => encode({ ...plan, mode: 2, total: 5, on: 4, off: 4 }, Date.UTC(2026, 2, 10)), /Water \+ pause/);
  });

  it("rejects invalid date and time inputs", () => {
    assert.throws(() => encode({ ...plan, date: "2026-02-30" }, Date.UTC(2026, 2, 10)), /Date/);
    assert.throws(() => encode({ ...plan, time: "24:00" }, Date.UTC(2026, 2, 10)), /Time/);
  });

  it("builds ZHA write and remove commands", () => {
    const ieee = "aa:bb:cc:dd:ee:ff:00:11";
    const write = command(ieee, 1, plan);
    assert.equal(write.command, 6);
    assert.equal(write.cluster_id, 0xfc11);
    assert.ok(Array.isArray(write.params.payload));
    const remove = command(ieee, 2, { slot: 3 }, true);
    assert.equal(remove.command, 7);
    assert.deepEqual(remove.params, { index: 3 });
    assert.throws(() => command("bad", 1, plan), /IEEE/);
  });

  it("resolves valve profiles and outlet counts", () => {
    assert.deepEqual(valveProfile("swv-zf2e"), { outlets: 2, volume: true });
    assert.deepEqual(valveProfile("SWV-ZNE"), { outlets: 1, volume: false });
    assert.equal(valveProfile("other"), undefined);
    assert.equal(outletCount("SWV-ZF2U"), 2);
    assert.equal(outletCount("SWV-ZFU"), 1);
    assert.equal(outletCount("SWV-ZN2X"), 2);
    assert.equal(outletCount("unknown"), 1);
  });

  it("validates endpoint and volume capability", () => {
    const dual = valveProfile("SWV-ZF2");
    validateTarget(dual, 2);
    assert.throws(() => validateTarget(dual, 3), /Endpoint/);
    const noVolume = valveProfile("SWV-ZNE");
    assert.throws(() => validateTarget(noVolume, 1, { mode: 1 }), /duration or intermittent/);
    validateTarget(noVolume, 1, { mode: 0 });
  });

  it("builds report keys and filters ZHA SWV choices", () => {
    assert.equal(reportKey(1, 4), "1:4");
    const devices = [
      {
        name: "Backyard", model: "SWV-ZFE", manufacturer: "SONOFF",
        identifiers: [["zha", "AA:BB:CC:DD:EE:FF:00:11"]],
      },
      {
        name: "Skip", model: "SWV-ZFE", manufacturer: "OTHER",
        identifiers: [["zha", "11:22:33:44:55:66:77:88"]],
      },
      {
        name_by_user: "Front", model: "SWV-ZF2", manufacturer: "sonoff",
        identifiers: [["zha", "22:33:44:55:66:77:88:99"], ["mqtt", "x"]],
      },
    ];
    assert.deepEqual(valveChoices(devices), [
      { ieee: "aa:bb:cc:dd:ee:ff:00:11", name: "Backyard", model: "SWV-ZFE" },
      { ieee: "22:33:44:55:66:77:88:99", name: "Front", model: "SWV-ZF2" },
    ]);
  });
});

test('week arrows update the dates and visible watering days in both directions', () => {
  const card = new (registry.get('swv-schedule'))();
  const ieee = '00:11:22:33:44:55:66:77';
  const today = new Date().toISOString().slice(0,10);
  const monday = Date.parse(today) - ((new Date(today).getUTCDay()+6)%7)*86400000;
  const nextMonday = new Date(monday+7*86400000).toISOString().slice(0,10);
  const payload = encode({slot:0, enabled:1, repeat:3, mask:127, date:nextMonday, time:'07:00', mode:0, total:10});
  card.setConfig({ieee, outlets:2});
  card.hass = {language:'en', config:{time_zone:'UTC'}, services:{swv_valve_schedule:{send:{}}},
    states:{sensor_unused:{}, ['sensor.swv_valve_schedule_'+ieee.replaceAll(':','')]:{attributes:{slots:{'1:0':{latest:'sent',sent:{payload}}}}}}};
  const elements = () => [...card.shadowRoot.walk()];
  const check = (weeks, expectedMarks) => {
    const date = days => new Date(monday+(7*weeks+days)*86400000).toISOString().slice(0,10);
    assert.ok(elements().some(e => e.textContent === date(0)+' – '+date(6).slice(5)), 'Incorrect week '+weeks);
    assert.equal(elements().filter(e => e.className === 'mark').length, expectedMarks);
  };
  const click = label => elements().find(e => e.textContent === label).onclick();
  check(0,0); click('›'); check(1,7); click('›'); check(2,7);
  click('‹'); check(1,7); click('‹'); check(0,0); click('‹'); check(-1,0);
});

test('rows start with time, sort across slots, and delete the original slot', () => {
  const card = new (registry.get('swv-schedule'))(), ieee='00:11:22:33:44:55:66:77';
  const slots={};
  for(const [slot,time,name] of [[0,'12:00','Lunch'],[4,'06:30','Morning']]){
    const payload=encode({slot,time,date:'2026-01-01',repeat:3,mask:127,mode:0,total:20,enabled:1});
    slots['1:'+slot]={name,latest:'sent',sent:{payload}};
  }
  card.setConfig({ieee,outlets:2});
  card.hass={language:'en',config:{time_zone:'UTC'},services:{swv_valve_schedule:{send:{}}},
    states:{['sensor.swv_valve_schedule_'+ieee.replaceAll(':','')]:{attributes:{slots}}}};
  const rows=[...card.shadowRoot.walk()].filter(e=>e.className==='row');
  assert.deepEqual(rows.map(e=>e.children[0].children[0].textContent),['06:30','12:00']);
  assert.deepEqual(rows[0].children[0].children.map(e=>e.textContent),['06:30','Morning · 20 min','Every day · Enabled']);
  rows[0].children[1].children.find(e=>e.textContent==='Delete').onclick();
  assert.deepEqual([...card.staged],[['1:4',null]]);
  const picker=()=>[...card.shadowRoot.walk()].find(e=>e.name==='outlet');
  assert.equal(picker().value,'1');
  picker().value='2';picker().onchange();
  assert.equal(picker().value,'2');
  assert.equal([...card.shadowRoot.walk()].filter(e=>e.className==='row').length,0);
  picker().value='1';picker().onchange();
  assert.deepEqual([...card.staged],[['1:4',null]]);
  assert.ok([...card.shadowRoot.walk()].some(e=>e.textContent?.includes('Pending removal')));

});

const ieee='00:11:22:33:44:55:66:77';
const plan={slot:0,time:'06:15',date:'2026-01-01',repeat:3,mask:127,mode:0,total:20,enabled:1,name:'Morning'};
function setup(model='SWV-ZF2'){
  const storage=new Map(), calls=[];
  window.localStorage={getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value)};
  const hass={config:{time_zone:'UTC'},user:{id:'owner'},states:{},services:{zha:{issue_zigbee_cluster_command:{}}},
    callService:async(...args)=>{calls.push(args);}};
  const create=(options={})=>{
    const card=new (registry.get('swv-schedule'))();
    card.setConfig({ieee,model,...options});card.hass=hass;
    return card;
  };
  return {hass,calls,create};
}
const all=card=>[...card.shadowRoot.walk()];
const button=(card,text)=>all(card).find(e=>e.textContent===text);
const field=(card,name)=>all(card).find(e=>e.name===name);
const submit=card=>all(card).find(e=>e.onsubmit).onsubmit({preventDefault(){}});
const save=async card=>{
  const action=button(card,'Save changes');assert.equal(action.disabled,false);
  await action.onclick();
};

test('single-outlet ZHA only: create, restore, edit and delete via the existing weekly UI',async()=>{
  const {create,calls,hass}=setup('SWV-ZFE');
  let card=create();
  assert.equal(field(card,'outlet'),undefined);
  button(card,'New plan').onclick();
  field(card,'name').value='Garden';
  button(card,'All week').onclick();submit(card);
  await save(card);
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].slice(0,2),['zha','issue_zigbee_cluster_command']);
  const msg=calls[0][2];
  assert.equal(msg.command,6);assert.equal(msg.endpoint_id,1);
  assert.equal(msg.params.payload.length,28);assert.equal(msg.params.payload[0],0);
  card=create();
  assert.ok(button(card,'Garden · 10 min'));
  assert.equal(all(card).find(e=>e.className==='plan-info').title,'Sent · unconfirmed');
  assert.equal(button(create({ieee:'00:11:22:33:44:55:66:78'}),'Garden · 10 min'),undefined);
  hass.user.id='guest';assert.equal(button(create(),'Garden · 10 min'),undefined);hass.user.id='owner';
  button(card,'Edit').onclick();field(card,'total').value=15;submit(card);await save(card);
  assert.equal(calls[1][2].params.payload[14],15);
  button(card,'Delete').onclick();await save(card);
  assert.equal(calls[2][2].command,7);assert.deepEqual(calls[2][2].params,{index:0});
  assert.equal(button(create(),'Edit'),undefined);
});

test('discarding an unsent copy never removes an unknown device slot',async()=>{
  const {create,calls}=setup();
  const card=create();
  card.staged.set('1:0',plan);card.updateList();await save(card);
  button(card,'Copy').onclick();field(card,'enabled').value='0';submit(card);
  assert.ok(card.staged.has('1:1'));
  all(card).filter(e=>e.textContent==='Delete')[1].onclick();
  assert.equal(card.staged.size,0);
  assert.equal(button(card,'Save changes').disabled,true);assert.equal(calls.length,1);
});

test('partial failure retains unsent drafts and isolates identical slot numbers across outlets',async()=>{
  const {create,hass,calls}=setup();
  hass.callService=async(...args)=>{calls.push(args);if(calls.length===2)throw Error('timeout');};
  const card=create();
  card.staged.set('1:0',plan);card.staged.set('2:0',{...plan,name:'Patio'});
  card.updateList();await save(card);
  assert.deepEqual([...card.staged.keys()],['2:0']);
  assert.equal(create().local.attributes.slots['2:0'],undefined);
  assert.ok(button(card,'1/2 · timeout'));
  await save(card);
  assert.deepEqual(calls.map(c=>c[2].endpoint_id),[1,2,2]);
  const restored=create();
  assert.ok(button(restored,'Morning · 20 min'));
  const outlet=field(restored,'outlet');outlet.value='2';outlet.onchange();
  assert.ok(button(restored,'Patio · 20 min'));
});

test('an early report wins, malformed or unrelated events are ignored and disconnect stops listening',async()=>{
  const {create,hass}=setup();
  let emit,stops=0;
  hass.connection={subscribeEvents:async(fn,type)=>{
    assert.equal(type,'zha_event');
    emit=data=>fn({data:{device_ieee:ieee,cluster_id:0xfc11,endpoint_id:1,...data}});
    return ()=>stops++;
  }};
  const card=create();card.isConnected=true;card.connectedCallback();
  hass.callService=async(_,__,msg)=>emit({command:'swv_schedule_report',args:msg.params});
  card.staged.set('1:0',plan);card.updateList();await save(card);
  assert.equal(all(card).find(e=>e.className==='plan-info').title,'Device report');
  emit({command:'swv_schedule_report',args:{payload:[0]}});
  const remove={command:'swv_schedule_removed',args:{index:0}};
  emit({...remove,device_ieee:'00:11:22:33:44:55:66:78'});
  emit({...remove,cluster_id:1});emit({...remove,endpoint_id:3});
  assert.ok(button(card,'Morning · 20 min'));
  emit(remove);assert.equal(button(card,'Edit'),undefined);
  card.disconnectedCallback();assert.equal(stops,1);
  emit({command:'swv_schedule_report',args:{payload:encode(plan)}});
  assert.equal(button(card,'Edit'),undefined);
});

test('server services retain priority; a failed send never retries via native ZHA',async()=>{
  for(const domain of ['swv_valve_schedule','swv_schedule_cache']){
    const {create,hass,calls}=setup();
    hass.services[domain]={send:{}};
    hass.callService=async(...args)=>{calls.push(args);throw Error('denied');};
    const card=create();card.staged.set('2:3',plan);card.updateList();await save(card);
    assert.equal(calls.length,1);assert.deepEqual(calls[0].slice(0,2),[domain,'send']);
    assert.equal(calls[0][2].payload[0],3);assert.equal(calls[0][2].name,'Morning');
    assert.equal(card.staged.size,1);
  }
});

test('missing services block saving; blocked browser storage keeps a successful command in memory',async()=>{
  const {create,hass,calls}=setup('SWV-ZNE');
  const card=create();card.staged.set('1:0',plan);
  const services=hass.services;hass.services={};card.hass=hass;
  assert.equal(button(card,'Save changes').disabled,true);
  window.localStorage.setItem=()=>{throw Error('blocked');};
  hass.services=services;card.hass=hass;await save(card);
  assert.equal(calls.length,1);assert.ok(button(card,'Morning · 20 min'));
  assert.ok(all(card).some(e=>e.textContent?.startsWith('Browser storage unavailable')));
});

test('switching valves during a batch stops the next write and keeps the new card isolated',async()=>{
  const {create,hass,calls}=setup();
  const card=create();
  hass.callService=async(...args)=>{
    calls.push(args);
    card.setConfig({ieee:'00:11:22:33:44:55:66:78',model:'SWV-ZF2'});
  };
  card.staged.set('1:0',plan);card.staged.set('2:0',plan);
  card.updateList();await save(card);
  assert.equal(calls.length,1);
  assert.equal(calls[0][2].ieee,ieee);
  assert.equal(button(card,'Edit'),undefined);
  assert.ok(button(create(),'Morning · 20 min'));
});

for(const [domain,sensor] of [['swv_valve_schedule','swv_valve_schedule'],['swv_schedule_cache','swv_schedule']]){
  test(domain+' preserves history during HA startup and resumes the original service',async()=>{
    const {create,hass,calls}=setup();
    const id='sensor.'+sensor+'_'+ieee.replaceAll(':','');
    const payload=encode(plan);
    hass.states[id]={attributes:{slots:{'1:0':{latest:'reported',reported:{payload},name:'Morning'}}}};
    const card=create();
    assert.ok(button(card,'Morning · 20 min'));
    button(card,'Delete').onclick();
    assert.equal(button(card,'Save changes').disabled,true);
    await button(card,'Save changes').onclick();
    assert.equal(calls.length,0);
    hass.services[domain]={send:{}};card.hass=hass;
    assert.ok(all(card).some(e=>e.textContent?.includes('Pending removal')));
    await save(card);
    assert.deepEqual(calls,[[domain,'send',{ieee,endpoint:1,slot:0}]]);
    hass.states[id]={attributes:{slots:{'1:0':{latest:'reported',reported:{payload:null}}}}};
    card.hass=hass;
    assert.equal(button(card,'Edit'),undefined);
  });
}

test('seasonal updates refresh the timeline and editor without losing input',()=>{
  const {create,hass}=setup();
  const months=Object.fromEntries('january february march april may june july august september october november december'.split(' ').map(k=>[k,'number.factor']));
  hass.services.swv_valve_schedule={send:{}};
  hass.states['sensor.swv_valve_schedule_'+ieee.replaceAll(':','')]={attributes:{
    months,slots:{'1:0':{latest:'reported',reported:{payload:encode({...plan,date:'2000-01-01'})}}}}};
  hass.states['number.factor']={state:'10'};
  const card=create();
  button(card,'Edit').onclick();field(card,'name').value='Garden';
  const mark=()=>all(card).find(e=>e.className==='mark');
  assert.ok(mark());assert.ok(button(card,'Monthly factor 100%'));
  hass.states={...hass.states,'number.factor':{state:'0'}};card.hass=hass;
  assert.equal(mark(),undefined);
  assert.ok(button(card,'Monthly factor 0%'));
  assert.equal(field(card,'name').value,'Garden');
});

test('weekly editor detects overnight conflicts on the other outlet and preserves drafts on cancel',async()=>{
  const {create,calls}=setup();
  const card=create();
  card.staged.set('2:5',{...plan,slot:5,time:'23:55',total:30,date:'2000-01-01'});card.updateList();
  button(card,'New plan').onclick();button(card,'All week').onclick();
  field(card,'time').value='00:10';submit(card);
  assert.ok(button(card,'Overlaps with EP 2 / Slot 6'));
  assert.equal(card.staged.size,1);
  field(card,'time').value='00:25';submit(card);
  assert.equal(card.staged.size,2);
  const confirm=window.confirm;
  try{window.confirm=()=>false;await save(card);}finally{window.confirm=confirm;}
  assert.equal(calls.length,0);assert.equal(card.staged.size,2);
  button(card,'Discard changes').onclick();
  assert.equal(card.staged.size,0);assert.equal(calls.length,0);
});

test('volume and intermittent editor modes survive reload, including units and repeat settings',async()=>{
  for(const [model,mode] of [['SWV-ZF2U',1],['SWV-ZNU',2]]){
    const {create,calls}=setup(model);
    let card=create();button(card,'New plan').onclick();
    field(card,'mode').value=String(mode);field(card,'repeat').value='2';
    field(card,'days').value='4';field(card,'unit').value='2';field(card,'amount').value='35';
    field(card,'limit').value='16';field(card,'on').value='3';field(card,'off').value='4';
    all(card).find(e=>e.onsubmit).onchange();
    assert.equal(field(card,'amount').disabled,mode!==1);
    assert.equal(field(card,'on').disabled,mode!==2);
    submit(card);await save(card);
    assert.equal(calls[0][2].params.payload[8],mode);
    card=create();button(card,'Edit').onclick();
    assert.equal(+field(card,'mode').value,mode);assert.equal(+field(card,'days').value,4);
    if(mode===1)assert.deepEqual(['unit','amount','limit'].map(k=>+field(card,k).value),[2,35,16]);
    else assert.deepEqual(['total','on','off'].map(k=>+field(card,k).value),[10,3,4]);
  }
});

test("the editor retries the device registry and updates valve capabilities on selection", async () => {
  const editor = new (registry.get("swv-schedule-editor"))();
  const changes = [];
  editor.dispatchEvent = event => changes.push([event.type, event.detail.config]);
  editor.setConfig({ ieee, endpoint: 2, title: "Garden" });
  const connection = { sendMessagePromise: async () => { throw Error("offline"); } };
  editor.hass = { connection };
  await Promise.resolve();
  assert.ok(button(editor, "Cannot read device registry."));
  const other = "00:11:22:33:44:55:66:78";
  connection.sendMessagePromise = async request => {
    assert.equal(request.type, "config/device_registry/list");
    return [
      { manufacturer: "SONOFF", model: "SWV-ZF2", identifiers: [["zha", ieee]] },
      { manufacturer: "SONOFF", model: "SWV-ZNE", identifiers: [["zha", other]] },
    ];
  };
  await button(editor, "Refresh").onclick();
  button(editor, "Use both outlets").onclick();
  assert.deepEqual(changes[0], ["config-changed", { ieee, endpoint: 2, title: "Garden", outlets: 2 }]);
  const select = all(editor).find(e => e.onchange);
  select.value = other;
  select.onchange();
  assert.deepEqual(changes[1], ["config-changed", {
    ieee: other, endpoint: 1, title: "Garden", outlets: 1, model: "SWV-ZNE",
  }]);
});

test('picker preview shows a read-only sample week until a valve is selected',()=>{
  const registration=window.customCards.find(c=>c.type==='swv-schedule');
  assert.equal(registration.preview,true);
  const Card=registry.get('swv-schedule');
  const stub=Card.getStubConfig();
  assert.equal(stub.ieee,undefined);
  const card=new Card();
  const {hass,calls}=setup();
  let subscriptions=0;
  hass.connection={subscribeEvents:async()=>{subscriptions++;return ()=>{};}};
  hass.services.swv_schedule_cache={send:{}};
  hass.devices={valve:{manufacturer:'SONOFF',model:'SWV-ZFE',identifiers:[['zha',ieee]]}};
  // HA supplies hass before attaching the element to the picker shadow root.
  card.setConfig(stub);card.hass=hass;
  card.getRootNode=()=>({host:{localName:'hui-card-picker'}});
  card.isConnected=true;card.connectedCallback();
  const checkPreview=()=>{
    assert.ok(button(card,'Weekly watering'));
    assert.ok(all(card).some(e=>e.textContent?.includes('Preview only')));
    assert.equal(all(card).filter(e=>e.className==='day').length,7);
    assert.ok(all(card).some(e=>e.className==='mark'));
    assert.ok(!all(card).some(e=>e.onclick||e.onchange));
    assert.equal(card.staged.size,0);
    assert.equal(card.local,null);
    assert.equal(card.available,false);
  };
  checkPreview();
  card.setConfig({...stub,ieee,model:'SWV-ZFE'});
  assert.ok(button(card,'New plan'));
  assert.ok(!all(card).some(e=>e.className==='mark'));
  assert.equal(card.available,true);
  card.setConfig(stub);card.hass=hass;
  checkPreview();
  card.disconnectedCallback();
  card.getRootNode=()=>({host:{localName:'hui-view'}});
  card.connectedCallback();
  assert.ok(button(card,'No water valve selected'));
  assert.ok(!all(card).some(e=>e.className==='mark'));
  assert.equal(subscriptions,0);
  assert.deepEqual(calls,[]);
});

test('an unbound dashboard explains setup without showing sample plans or selecting a valve',()=>{
  const {create,hass,calls}=setup();
  hass.language='zh-Hans';
  hass.devices={valve:{manufacturer:'SONOFF',model:'SWV-ZF2',identifiers:[['zha',ieee]]}};
  const card=create({ieee:undefined,model:undefined});
  card.preview=true; // Dashboard edit mode is not the card picker.
  card.connectedCallback();
  assert.ok(button(card,'尚未选择水阀设备'));
  assert.ok(all(card).some(e=>e.textContent?.includes('Device')&&e.textContent.includes('保存')));
  assert.ok(!all(card).some(e=>e.className==='row'||e.className==='day'||e.onclick||e.onchange));
  assert.equal(card.config.ieee,undefined);
  assert.equal(card.available,false);
  assert.equal(card.local,null);
  card.setConfig({ieee,model:'SWV-ZF2'});
  assert.ok(button(card,'New plan'));
  assert.equal(button(card,'尚未选择水阀设备'),undefined);
  card.setConfig({ieee:'',model:'SWV-ZF2'});
  assert.ok(button(card,'尚未选择水阀设备'));
  assert.equal(button(card,'New plan'),undefined);
  assert.equal(card.local,null);
  assert.deepEqual(calls,[]);
});
