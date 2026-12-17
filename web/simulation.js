/* A browser-side functional bench, not an instruction-set ESP32 emulator. */
class FunctionalBench {
  constructor(onSerial) {
    this.onSerial = onSerial;
    this.running = false;
    this.elapsed = 0;
    this.input = 28;
    this.button = false;
    this.mode = 'blink';
    this.period = 1000;
    this.output = 0;
    this.history = [];
    this.config = {};
    this.lastSerial = -1;
    this.lastFrame = performance.now();
    this.svg = document.querySelector('#circuit');
    this.canvas = document.querySelector('#waveform');
    this.render();
    this.timer = setInterval(() => this.tick(), 50);
  }
  element(name, attributes, text) {
    const n = document.createElementNS('http://www.w3.org/2000/svg', name);
    for (const [key, value] of Object.entries(attributes || {})) n.setAttribute(key, value);
    if (text !== undefined) n.textContent = text;
    this.svg.append(n);
    return n;
  }
  setDesign(config) {
    this.config = config || {};
    this.running = false; this.elapsed = 0; this.lastSerial = -1; this.history = [];
    this.render(); this.update();
  }
  render() {
    this.svg.replaceChildren();
    const gpio = (this.config.pins || []).filter(p => /GPIO/i.test(p.pin_name || '') || p.gpio !== undefined);
    const output = gpio.find(p => /led|output|输出/i.test(p.function || '')) || gpio[0];
    const input = gpio.find(p => /adc|input|输入/i.test(p.function || '')) || gpio[1];
    const outLabel = output ? (output.net || output.pin_name) : 'OUT · 演示';
    const inLabel = input ? (input.net || input.pin_name) : 'IN · 演示';
    this.element('path', {d:'M 40 30 H 250 V 58 M 250 182 V 211 H 40',class:'wire power'});
    this.element('text',{x:43,y:24,class:'circuit-tiny'},'虚拟电源');
    this.element('path',{d:'M 250 211 H 435 M 430 206 H 440 M 432 210 H 438 M 434 214 H 436',class:'wire'});
    this.inputWire = this.element('path',{d:'M 112 111 H 175',class:'wire'});
    this.outputWire = this.element('path',{d:'M 325 97 H 365 V 74 H 404 M 418 88 V 211',class:'wire'});
    this.element('path',{d:'M 93 178 H 151 V 147 H 175',class:'wire'});
    this.element('rect',{x:175,y:58,width:150,height:124,rx:7,class:'chip-rect'});
    for (let i=0;i<8;i++) {
      this.element('rect',{x:169,y:72+i*13,width:6,height:5,class:'pin-pad'});
      this.element('rect',{x:325,y:72+i*13,width:6,height:5,class:'pin-pad'});
    }
    this.element('text',{x:250,y:104,'text-anchor':'middle',class:'chip-label'},this.config.chip || 'ESP32');
    this.element('text',{x:250,y:122,'text-anchor':'middle',class:'chip-mark'},'FUNCTIONAL MODEL');
    this.element('text',{x:183,y:151,class:'circuit-tiny'},String(inLabel).slice(0,18));
    this.element('text',{x:183,y:166,class:'circuit-tiny'},String(outLabel).slice(0,18));
    this.element('rect',{x:29,y:85,width:83,height:56,rx:5,class:'component-rect'});
    this.element('text',{x:70,y:103,'text-anchor':'middle',class:'circuit-label'},'虚拟输入');
    this.adcText=this.element('text',{x:70,y:124,'text-anchor':'middle',class:'circuit-tiny'},'ADC 1147');
    this.element('rect',{x:45,y:165,width:48,height:25,rx:12,class:'component-rect'});
    this.buttonText=this.element('text',{x:69,y:181,'text-anchor':'middle',class:'circuit-tiny'},'BUTTON');
    this.element('rect',{x:365,y:69,width:20,height:10,rx:1,class:'component-rect'});
    this.led=this.element('circle',{cx:418,cy:74,r:13,class:'led-bulb'});
    this.element('text',{x:418,y:106,'text-anchor':'middle',class:'circuit-label'},'逻辑输出');
    this.outputText=this.element('text',{x:418,y:123,'text-anchor':'middle',class:'led-caption'},'LOW');
    this.element('text',{x:250,y:206,'text-anchor':'middle',class:'circuit-tiny'},this.config.approved ? '使用已确认的 MCU / 引脚标识 · 虚拟外设' : '仅演示接线 · 无硬件选型结论');
  }
  useCodeTiming(code) {
    const match = code.match(/(?:pdMS_TO_TICKS|\bdelay)\s*\(\s*(\d+)\s*\)/);
    if (match) {
      this.period = Math.min(60000, Math.max(50, Number(match[1])));
      return this.period;
    }
    return null;
  }
  tick() {
    const now = performance.now();
    const delta = Math.min(300, now - this.lastFrame);
    this.lastFrame = now;
    if (this.running) {
      this.elapsed += delta;
      this.output = this.mode === 'button' ? Number(this.button) : this.mode === 'threshold' ? Number(this.input >= 50) : Math.floor(this.elapsed / this.period) % 2;
      this.history.push({output:this.output,input:this.input/100});
      if (this.history.length > 170) this.history.shift();
      const second = Math.floor(this.elapsed / 1000);
      if (second !== this.lastSerial) {
        this.lastSerial = second;
        this.onSerial('[SIM] '+JSON.stringify({version:1,type:'telemetry',seq:second+1,timestamp_ms:Math.floor(this.elapsed),payload:{uptime_ms:Math.floor(this.elapsed),input:this.input,adc:Math.round(this.input*40.95),output:this.output,simulated:true}})+'\n');
      }
    }
    this.update();
  }
  update() {
    if (!this.led) return;
    this.led.setAttribute('class','led-bulb'+(this.output?' on':''));
    this.outputWire.setAttribute('class','wire'+(this.running&&this.output?' high':''));
    this.inputWire.setAttribute('class','wire'+(this.running?' high':''));
    this.outputText.textContent = this.output ? 'HIGH' : 'LOW';
    this.adcText.textContent = 'ADC '+Math.round(this.input*40.95);
    this.buttonText.textContent = this.button ? 'PRESSED' : 'BUTTON';
    document.querySelector('#sim-time').textContent = (this.elapsed/1000).toFixed(1)+' s';
    const w = this.canvas.clientWidth || 250, h = this.canvas.clientHeight || 35;
    const dpr = window.devicePixelRatio || 1;
    if (this.canvas.width !== Math.round(w*dpr) || this.canvas.height !== Math.round(h*dpr)) {
      this.canvas.width = Math.round(w*dpr); this.canvas.height = Math.round(h*dpr);
    }
    const c = this.canvas.getContext('2d');
    c.setTransform(dpr,0,0,dpr,0,0);c.clearRect(0,0,w,h);
    c.strokeStyle='#eee';c.lineWidth=1;c.beginPath();c.moveTo(0,h-4);c.lineTo(w,h-4);c.stroke();
    for(const [key,color] of [['input','#c5ab8b'],['output','#829ea9']]) {
      c.strokeStyle=color;c.lineWidth=1.2;c.beginPath();
      this.history.forEach((v,i)=>{const x=w*i/169,y=h-5-v[key]*(h-10);if(i===0)c.moveTo(x,y);else c.lineTo(x,y);});c.stroke();
    }
  }
  snapshot() {
    return {mode:this.mode,input:this.input,button:this.button,period_ms:this.period,elapsed_ms:Math.round(this.elapsed),output:this.output,
      model:'gpio-adc-uart-functional-v1',chip:this.config.chip||'ESP32',approved_pin_labels:Boolean(this.config.approved),firmware_execution:false,samples:this.history};
  }
}
window.FunctionalBench = FunctionalBench;
