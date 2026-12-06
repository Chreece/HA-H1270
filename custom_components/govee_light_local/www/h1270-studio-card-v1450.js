const H1270_ROWS = [8,12,16,18,20,22,24,24,26,26,28,28,28,28,28,28,28,28,26,26,24,24,22,20,18,16,12,8];
const H1270_AUX_EFFECTS = [
  [0,"Fade / pulse"],[1,"Move up"],[2,"Move down"],[3,"Move left"],[4,"Move right"],
  [5,"Move up-left"],[6,"Move up-right"],[7,"Move down-left"],[8,"Move down-right"],
  [9,"Rotate clockwise"],[10,"Rotate counter-clockwise"],[11,"Static"],
  [12,"Flash / blink (observed)"],[13,"Fade in / out"],
];
const H1270_PRESETS = [
  ["home_cozy","Cozy home","Home",false],["home_coffee","Coffee break","Home",false],["home_heart","Love","Home",false],
  ["celebration_birthday","Birthday cake","Celebrations",false],["celebration_balloons","Balloons","Celebrations",false],
  ["party_neon_burst","Neon burst","Parties",false],["holiday_christmas_tree","Christmas tree","Holidays",false],
  ["holiday_pumpkin","Pumpkin","Holidays",false],["holiday_firework","Holiday fireworks","Holidays",false],
  ["season_spring_flower","Spring flower","Seasons",false],["season_summer_sun","Summer sun","Seasons",false],
  ["season_autumn_leaf","Autumn leaf","Seasons",false],["season_winter_snowflake","Winter snowflake","Seasons",false],
  ["portrait_mona_lisa","Mona Lisa","Portraits",false],["portrait_girl_with_pearl","Girl with a Pearl Earring","Portraits",false],
  ["people_einstein","Einstein","People",false],["people_marilyn","Marilyn","People",false],
  ["meme_dogeish","Doge-ish","Memes",false],["meme_deal_with_it","Deal with it","Memes",false],["meme_stonks","Stonks","Memes",false],
  ["party_confetti","Confetti","Parties",true],["party_disco","Disco","Parties",true],["celebration_candles","Candles flicker","Celebrations",true],
  ["holiday_tree_twinkle","Twinkling tree","Holidays",true],["holiday_fireworks","Fireworks loop","Holidays",true],
  ["season_snowfall","Snowfall","Seasons",true],["season_falling_leaves","Falling leaves","Seasons",true],
  ["home_heartbeat","Heartbeat","Home",true],["party_equalizer","Equalizer","Parties",true],["meme_wink","Wink face","Memes",true],
];

const H1270_I18N = {
  en: {layers:"Layers",tools:"Tools",entity:"H1270 light",target:"Target",main:"Main",background:"Background",both:"Both",primary:"PRIMARY",aux:"AUX",paint:"Paint",erase:"Erase",clear:"Clear",fill:"Fill",send:"Send scene",brightness:"Brightness",effect:"Effect",speed:"Speed",cycle:"Cycle",status:"Ready",on:"On",off:"Off",apply:"Apply",text:"Text",presets:"Presets",ai:"AI",frames:"Frames",subtitle:"Full local H1270 control",pixel_editor:"Pixel editor",edit_layer:"Edit layer",preview:"Composite preview",layer_actions:"Layer actions",protocol_details:"Protocol details",motion_controls:"Motion & brightness",motion_hint:"PRIMARY stays underneath; AUX is the animated foreground.",primary_brightness:"PRIMARY brightness",aux_effect:"AUX effect",aux_brightness:"AUX brightness",aux_speed:"AUX speed",aux_cycle:"AUX cycle",upload_transition:"Upload transition",preblank:"Clear target before upload",send_ble:"Send via BLE-v2",ble_note:"Exact 616 Main rendering + 76 halo source coordinates",legacy:"Legacy frame animation",legacy_note:"Optional frame-by-frame PRIMARY animation.",add_frame:"Add frame",remove_frame:"Remove last",send_frames:"Send frames",logical:"28×28 logical",physical_main:"616 Main",halo_pixels:"76 halo src",draw_target:"Target",draw_layer:"Layer",draw_preview:"Preview",draw_send:"Send scene",draw_copy:"Copy layer",badge_ble:"616 Main + 76 halo src",layer_protocol_hint:"PRIMARY = persistent base · AUX black = transparent · AUX non-black = foreground · 76 source coordinates on the 28×28 perimeter drive the halo for Background/Both."},
  de: {layers:"Ebenen",tools:"Werkzeuge",entity:"H1270-Licht",target:"Ziel",main:"Hauptlicht",background:"Hintergrund",both:"Beide",primary:"PRIMARY",aux:"AUX",paint:"Malen",erase:"Radierer",clear:"Löschen",fill:"Füllen",send:"Szene senden",brightness:"Helligkeit",effect:"Effekt",speed:"Tempo",cycle:"Zyklus",status:"Bereit",on:"Ein",off:"Aus",apply:"Anwenden",text:"Text",presets:"Presets",ai:"KI",frames:"Frames",subtitle:"Vollständige lokale H1270-Steuerung",pixel_editor:"Pixel-Editor",edit_layer:"Ebene bearbeiten",preview:"Komposit-Vorschau",layer_actions:"Ebenenaktionen",protocol_details:"Protokolldetails",motion_controls:"Bewegung & Helligkeit",motion_hint:"PRIMARY bleibt im Hintergrund; AUX ist die animierte Vordergrundebene.",primary_brightness:"PRIMARY-Helligkeit",aux_effect:"AUX-Effekt",aux_brightness:"AUX-Helligkeit",aux_speed:"AUX-Tempo",aux_cycle:"AUX-Zyklus",upload_transition:"Upload-Übergang",preblank:"Ziel vor Upload löschen",send_ble:"Über BLE-v2 senden",ble_note:"Exaktes 616-Main-Rendering + 76 Halo-Quellkoordinaten",legacy:"Legacy-Frameanimation",legacy_note:"Optionale PRIMARY-Animation Bild für Bild.",add_frame:"Frame hinzufügen",remove_frame:"Letzten entfernen",send_frames:"Frames senden",logical:"28×28 logisch",physical_main:"616 Main",halo_pixels:"76 Halo-Quelle",draw_target:"Ziel",draw_layer:"Ebene",draw_preview:"Vorschau",draw_send:"Szene senden",draw_copy:"Ebene kopieren",badge_ble:"616 Main + 76 Halo-Quelle",layer_protocol_hint:"PRIMARY = dauerhafte Basis · AUX schwarz = transparent · AUX nicht-schwarz = Vordergrund · 76 Quellkoordinaten am 28×28-Rand treiben den Halo für Hintergrund/Beide."},
  el: {layers:"Επίπεδα",tools:"Εργαλεία",entity:"Φως H1270",target:"Στόχος",main:"Κύριο",background:"Φόντο",both:"Και τα δύο",primary:"PRIMARY",aux:"AUX",paint:"Ζωγραφική",erase:"Σβήσιμο",clear:"Καθαρισμός",fill:"Γέμισμα",send:"Αποστολή σκηνής",brightness:"Φωτεινότητα",effect:"Εφέ",speed:"Ταχύτητα",cycle:"Κύκλος",status:"Έτοιμο",on:"On",off:"Off",apply:"Εφαρμογή",text:"Κείμενο",presets:"Προεπιλογές",ai:"AI",frames:"Καρέ",subtitle:"Πλήρης τοπικός έλεγχος H1270",pixel_editor:"Επεξεργαστής pixel",edit_layer:"Επεξεργασία επιπέδου",preview:"Προεπισκόπηση σύνθεσης",layer_actions:"Ενέργειες επιπέδου",protocol_details:"Λεπτομέρειες πρωτοκόλλου",motion_controls:"Κίνηση & φωτεινότητα",motion_hint:"Το PRIMARY μένει στη βάση· το AUX είναι το κινούμενο προσκήνιο.",primary_brightness:"Φωτεινότητα PRIMARY",aux_effect:"Εφέ AUX",aux_brightness:"Φωτεινότητα AUX",aux_speed:"Ταχύτητα AUX",aux_cycle:"Κύκλος AUX",upload_transition:"Μετάβαση αποστολής",preblank:"Καθαρισμός στόχου πριν την αποστολή",send_ble:"Αποστολή μέσω BLE-v2",ble_note:"Ακριβής απόδοση 616 Main + 76 συντεταγμένες πηγής halo",legacy:"Παλιό animation καρέ",legacy_note:"Προαιρετικό animation PRIMARY καρέ-καρέ.",add_frame:"Προσθήκη καρέ",remove_frame:"Αφαίρεση τελευταίου",send_frames:"Αποστολή καρέ",logical:"28×28 λογικό",physical_main:"616 Main",halo_pixels:"76 πηγές halo",draw_target:"Στόχος",draw_layer:"Επίπεδο",draw_preview:"Προεπισκόπηση",draw_send:"Αποστολή σκηνής",draw_copy:"Αντιγραφή επιπέδου",badge_ble:"616 Main + 76 πηγές halo",layer_protocol_hint:"PRIMARY = μόνιμη βάση · AUX μαύρο = διαφανές · AUX μη-μαύρο = προσκήνιο · 76 συντεταγμένες πηγής στην περίμετρο 28×28 οδηγούν το halo για Φόντο/Και τα δύο."},
};
Object.assign(H1270_I18N.en,{screen_sync:"Screen Sync",waiting_video:"Waiting for video",waiting_lamp:"Waiting for lamp",receiving_video:"Receiving video",starting_sync:"Starting Screen Sync",sync_stopped:"Stopped",sync_error:"Screen Sync error",compatible_sources:"Compatible udpraw sources: HyperHDR and Hyperion."});
Object.assign(H1270_I18N.de,{screen_sync:"Screen Sync",waiting_video:"Warte auf Video",waiting_lamp:"Warte auf Lampe",receiving_video:"Video wird empfangen",starting_sync:"Screen Sync startet",sync_stopped:"Gestoppt",sync_error:"Screen-Sync-Fehler",compatible_sources:"Kompatible udpraw-Quellen: HyperHDR und Hyperion."});
Object.assign(H1270_I18N.el,{screen_sync:"Screen Sync",waiting_video:"Αναμονή για βίντεο",waiting_lamp:"Αναμονή για τη λάμπα",receiving_video:"Λήψη βίντεο",starting_sync:"Εκκίνηση Screen Sync",sync_stopped:"Σταματημένο",sync_error:"Σφάλμα Screen Sync",compatible_sources:"Συμβατές πηγές udpraw: HyperHDR και Hyperion."});

Object.assign(H1270_I18N.en,{layers:"Draw",media:"Image / GIF",draw_mode:"Draw mode",draw_unavailable:"HA lights unavailable in Draw mode",exit_draw:"Exit Draw mode",sync:"Sync",sync_entities:"Sync entities",sync_auto:"Auto-start",sync_unavailable:"HA lights unavailable during video",sync_save:"Save sync settings",govee_geometry:"Govee-style canvas: central 28×28 source grid plus two visual halo tracks. Both tracks mirror the same proven 76 perimeter source coordinates; they are not separate protocol channels."});
Object.assign(H1270_I18N.de,{layers:"Zeichnen",media:"Bild / GIF",draw_mode:"Zeichenmodus",draw_unavailable:"HA-Lichter im Zeichenmodus nicht verfügbar",exit_draw:"Zeichenmodus beenden",sync:"Sync",sync_entities:"Sync-Entitäten",sync_auto:"Autostart",sync_unavailable:"HA-Lichter bei Video nicht verfügbar",sync_save:"Sync-Einstellungen speichern",govee_geometry:"Govee-Ansicht: zentrales 28×28-Quellraster plus zwei visuelle Halo-Ringe. Beide spiegeln dieselben 76 nachgewiesenen Rand-Quellkoordinaten; es sind keine getrennten Protokollkanäle."});
Object.assign(H1270_I18N.el,{layers:"Ζωγραφική",media:"Εικόνα / GIF",draw_mode:"Λειτουργία ζωγραφικής",draw_unavailable:"Μη διαθέσιμα φώτα HA στη ζωγραφική",exit_draw:"Έξοδος από ζωγραφική",sync:"Συγχρονισμός",sync_entities:"Οντότητες συγχρονισμού",sync_auto:"Αυτόματη εκκίνηση",sync_unavailable:"Μη διαθέσιμα φώτα HA κατά το βίντεο",sync_save:"Αποθήκευση ρυθμίσεων sync",govee_geometry:"Προβολή τύπου Govee: κεντρικό πλέγμα πηγής 28×28 και δύο οπτικοί δακτύλιοι halo. Και οι δύο καθρεφτίζουν τις ίδιες 76 αποδεδειγμένες συντεταγμένες πηγής περιμέτρου· δεν είναι ξεχωριστά κανάλια πρωτοκόλλου."});

Object.assign(H1270_I18N.en,{no_device:"No H1270 lamp found",device_unreachable:"The lamp cannot be reached. Check its power and connection.",status_unreachable:"Cannot connect to Home Assistant to check the lamp."});
Object.assign(H1270_I18N.de,{no_device:"Keine H1270-Lampe gefunden",device_unreachable:"Die Lampe ist nicht erreichbar. Stromversorgung und Verbindung prüfen.",status_unreachable:"Keine Verbindung zu Home Assistant, um die Lampe zu prüfen."});
Object.assign(H1270_I18N.el,{no_device:"Δεν βρέθηκε λάμπα H1270",device_unreachable:"Η λάμπα δεν είναι προσβάσιμη. Ελέγξτε την τροφοδοσία και τη σύνδεσή της.",status_unreachable:"Δεν υπάρχει σύνδεση με το Home Assistant για έλεγχο της λάμπας."});

const H1270_PROGRESS_I18N = {
  en: {
    queued:"Starting upload", encode:"Preparing canvas", encoded:"Canvas ready",
    prepare_target:"Clearing target temporarily — expected", target_ready:"Target ready",
    ble_resolve:"Finding lamp", ble_connect:"Connecting to lamp", ble_connected:"Bluetooth connected",
    notifications:"Opening secure channel", handshake:"Authenticating BLE-v2",
    authenticated:"Authenticated", a4_upload:"Uploading scene", a4_frame:"Uploading frame",
    a4_ack_wait:"Waiting for scene acknowledgement", a4_ack:"Scene data accepted",
    activation:"Activating scene", activation_ack_wait:"Waiting for activation acknowledgement",
    complete:"Verified — scene accepted by lamp", failed:"Upload failed",
    transport:"Authenticated BLE-v2", elapsed:"Elapsed"
  },
  de: {
    queued:"Upload wird gestartet", encode:"Leinwand wird vorbereitet", encoded:"Leinwand bereit",
    prepare_target:"Ziel wird vorübergehend gelöscht — erwartet", target_ready:"Ziel bereit",
    ble_resolve:"Lampe wird gesucht", ble_connect:"Verbindung zur Lampe", ble_connected:"Bluetooth verbunden",
    notifications:"Sicherer Kanal wird geöffnet", handshake:"BLE-v2 wird authentifiziert",
    authenticated:"Authentifiziert", a4_upload:"Szene wird übertragen", a4_frame:"Frame wird übertragen",
    a4_ack_wait:"Warte auf Szenenbestätigung", a4_ack:"Szenendaten akzeptiert",
    activation:"Szene wird aktiviert", activation_ack_wait:"Warte auf Aktivierungsbestätigung",
    complete:"Verifiziert — Szene von der Lampe akzeptiert", failed:"Upload fehlgeschlagen",
    transport:"Authentifiziertes BLE-v2", elapsed:"Dauer"
  },
  el: {
    queued:"Έναρξη αποστολής", encode:"Προετοιμασία καμβά", encoded:"Ο καμβάς είναι έτοιμος",
    prepare_target:"Προσωρινός καθαρισμός στόχου — αναμενόμενο", target_ready:"Ο στόχος είναι έτοιμος",
    ble_resolve:"Εντοπισμός λάμπας", ble_connect:"Σύνδεση με τη λάμπα", ble_connected:"Το Bluetooth συνδέθηκε",
    notifications:"Άνοιγμα ασφαλούς καναλιού", handshake:"Πιστοποίηση BLE-v2",
    authenticated:"Πιστοποιήθηκε", a4_upload:"Αποστολή σκηνής", a4_frame:"Αποστολή καρέ",
    a4_ack_wait:"Αναμονή επιβεβαίωσης σκηνής", a4_ack:"Τα δεδομένα σκηνής έγιναν δεκτά",
    activation:"Ενεργοποίηση σκηνής", activation_ack_wait:"Αναμονή επιβεβαίωσης ενεργοποίησης",
    complete:"Επιβεβαιώθηκε — η λάμπα δέχτηκε τη σκηνή", failed:"Η αποστολή απέτυχε",
    transport:"Πιστοποιημένο BLE-v2", elapsed:"Χρόνος"
  }
};

function h1270Lang(hass) {
  return String(hass?.locale?.language || hass?.language || document.documentElement?.lang || navigator.language || "en")
    .toLowerCase().replaceAll("_","-").split("-")[0];
}
function h1270T(hass,key) { const l=h1270Lang(hass); return H1270_I18N[l]?.[key] || H1270_I18N.en[key] || key; }
function h1270Esc(value) { return String(value ?? "").replaceAll("&","&amp;").replaceAll('"',"&quot;").replaceAll("<","&lt;").replaceAll(">","&gt;"); }
function h1270Grid() { return Array.from({length:28},()=>Array.from({length:28},()=>"#000000")); }
function h1270Rgb(hex) {
  const raw=String(hex||"#000000").replace("#","").padEnd(6,"0").slice(0,6);
  return [parseInt(raw.slice(0,2),16)||0,parseInt(raw.slice(2,4),16)||0,parseInt(raw.slice(4,6),16)||0];
}
async function h1270FetchDevices(hass) {
  const result=await hass.callWS({type:"call_service",domain:"govee_light_local",service:"h1270_get_devices",service_data:{},return_response:true});
  const response=result?.response??result;
  if(!Array.isArray(response?.devices))throw new Error("H1270 device status is unavailable");
  return response.devices;
}
function h1270Lights(hass, devices=null) {
  if(Array.isArray(devices))return devices;

  if (!hass?.states) return [];
  return Object.entries(hass.states).filter(([id,s])=>{
    if (!id.startsWith("light.") || !s || String(s.state).toLowerCase()==="unknown") return false;
    const a=s.attributes||{};
    if (String(a.h1270_effect_scope||"") !== "both") return false;
    return Number(a.h1270_matrix_main_pixels)===616 || Number(a.h1270_effect_count)>0 || String(a.h1270_effect_transport||"").includes("ble_v2");
  }).map(([entity_id,s])=>({entity_id,name:String(s.attributes?.friendly_name||entity_id),available:!["unknown","unavailable"].includes(String(s.state).toLowerCase())}))
    .sort((a,b)=>a.name.localeCompare(b.name));
}

class GoveeH1270StudioCard extends HTMLElement {
  static getStubConfig() { return {title:"H1270 Studio"}; }
  static getConfigElement() { return document.createElement("govee-h1270-studio-card-editor"); }

  constructor() {
    super();
    this._root=this.attachShadow({mode:"open"});
    this._hass=null; this._config={}; this._rendered=false; this._entitySig="";
    this._selected=""; this._busy=false; this._status="Ready"; this._drawing=false; this._pointer=null;
    this._upload=null; this._uploadTimer=null; this._progressUnsub=null; this._progressSubPromise=null;
    this._motionPanel="";
    this._primary=h1270Grid(); this._aux=h1270Grid(); this._frames=[];
    this._screenSync=false; this._screenSyncStatus="stopped"; this._syncAutoStart=false; this._syncUnavailable=false; this._syncFps=8; this._drawMode=false; this._drawUnavailable=false;
    this._aiLoaded=false; this._llmEntities=[]; this._imageTasks=[]; this._hasImageService=false;
    this._s={tab:"layers",target:"both",editLayer:"primary",preview:true,color:"#00d4ff",tool:"paint",preblank:true,
      primaryBrightness:100,auxEffect:4,auxSpeed:76,auxBrightness:100,auxCycle:10000,
      screenSyncPort:19447,screenSyncFps:8,toolSection:"text",text:"HELLO",textMode:"static",textFont:"pixel_5x7",textScale:1,textStyle:"normal",
      textColor:"#ffffff",textBg:"#000000",textAlign:"center",textDirection:"left",textSeconds:4,textSpacing:1,
      preset:H1270_PRESETS[0][0],presetTarget:"both",aiPrompt:"",aiEntity:"auto",aiMode:"static",aiFrames:6,aiMethod:"pixel",imageTask:"auto"};
    this._active=new Set();
    for (let y=0;y<28;y++) { const w=H1270_ROWS[y], start=(28-w)>>1; for(let x=start;x<start+w;x++) this._active.add(`${x},${y}`); }
    this._perim=[];
    for (const k of this._active) {
      const [x,y]=k.split(",").map(Number);
      if ([[1,0],[-1,0],[0,1],[0,-1]].some(([dx,dy])=>!this._active.has(`${x+dx},${y+dy}`))) this._perim.push([x,y]);
    }
    this._perim.sort((a,b)=>this._angle(a[0],a[1])-this._angle(b[0],b[1]));
    this._perimSet=new Set(this._perim.map(([x,y])=>`${x},${y}`));
  }

  setConfig(config) {
    this._config={...config};
    if (config?.entity) this._selected=String(config.entity);
    if (["main","background","both"].includes(config?.default_target)) this._s.target=config.default_target;
    this._render();
  }
  set hass(hass) {
    this._hass=hass;
    this._ensureProgressSubscription();
    this._ensureDevicePolling();
    const lights=this._lights();
    const active=(this._selected&&lights.some(x=>x.entity_id===this._selected))?this._selected:(lights[0]?.entity_id||"");
    const attrs=lights.find(x=>x.entity_id===active)?.attributes||hass?.states?.[active]?.attributes||{};
    const ss=attrs.h1270_screen_sync||attrs.h1270_razer_state?.screen_sync||{};
    const dm=attrs.h1270_draw_mode||{};
    this._screenSync=Boolean(ss.armed);
    this._screenSyncStatus=String(ss.status||"stopped");
    this._syncAutoStart=Boolean(ss.auto_start);
    this._syncUnavailable=Boolean(ss.lights_unavailable);
    this._syncFps=Number(ss.target_fps||ss.configured_fps||8);
    this._drawMode=Boolean(attrs.h1270_draw_mode_active??dm.active);
    this._drawUnavailable=Boolean(attrs.h1270_draw_mode_lights_unavailable??dm.lights_unavailable);
    if(Number(ss.port||ss.configured_port)>=1024)this._s.screenSyncPort=Number(ss.port||ss.configured_port);
    if(this._syncFps>=1)this._s.screenSyncFps=this._syncFps;
    const sig=lights.map(x=>`${x.entity_id}|${x.name}|${x.available}`).join(";")+`|${h1270Lang(hass)}|${active}|${Boolean(this._drawMode)}|${Boolean(this._drawUnavailable)}|${Boolean(ss.armed)}|${ss.status||""}|${Boolean(ss.video_active)}|${ss.port||""}|${ss.configured_port||""}|${Boolean(ss.auto_start)}|${Boolean(ss.lights_unavailable)}|${ss.target_fps||ss.configured_fps||""}`;
    if (!this._rendered || sig!==this._entitySig) { this._entitySig=sig; this._render(); }
  }
  getCardSize() { return 10; }
  _t(k){ return h1270T(this._hass,k); }
  _activeEntity(){ const lights=this._lights(); if (this._selected && lights.some(x=>x.entity_id===this._selected)) return this._selected; this._selected=lights[0]?.entity_id||""; return this._selected; }
  _lights(){return h1270Lights(this._hass,this._devices);}
  _deviceAvailable(){return this._lights().find(x=>x.entity_id===this._activeEntity())?.available===true;}
  connectedCallback(){this._ensureDevicePolling();}
  _ensureDevicePolling(){
    if(!this._hass||!this.isConnected)return;
    if(!this._deviceTimer){
      this._deviceTimer=setInterval(()=>this._refreshDeviceStatus(),5000);
      this._refreshDeviceStatus();
    }
  }
  async _refreshDeviceStatus(){
    if(!this._hass||this._deviceRequest)return;
    const hass=this._hass;
    const request=h1270FetchDevices(hass);
    this._deviceRequest=request;
    try{
      const devices=await request;
      if(this._deviceRequest!==request)return;
      this._devices=devices;
      this._deviceStatusError=false;
    }catch(err){
      if(this._deviceRequest!==request)return;
      this._deviceStatusError=true;
      // Preserve identity/selection while the HA connection is unavailable.
      this._devices=this._lights().map(device=>({...device,available:false}));
    }finally{
      if(this._deviceRequest===request){
        this._deviceRequest=null;
        if(this.isConnected)this.hass=this._hass;
      }
    }
  }
  _angle(x,y){ let a=Math.atan2(y-13.5,x-13.5); if(a<0)a+=Math.PI*2; return a; }
  _isActive(x,y){ return this._active.has(`${x},${y}`); }
  _isPerim(x,y){ return this._perimSet.has(`${x},${y}`); }

  _getUploadState(){
    if(!this._upload){
      this._upload={visible:false,active:false,operationId:"",stage:"",percent:0,outcome:"idle",startedAt:0,message:"",details:{}};
    }
    return this._upload;
  }
  _progressStrings(){
    const lang=h1270Lang(this._hass);
    return H1270_PROGRESS_I18N[lang] || H1270_PROGRESS_I18N.en;
  }
  _progressMessage(stage,data={}){
    const t=this._progressStrings();
    if(stage==="a4_frame"){
      const frame=Number(data.frame||0),total=Number(data.total_frames||0);
      return total>0?`${t.a4_frame} ${frame}/${total}`:t.a4_frame;
    }
    if(stage==="failed"){
      const base=t.failed;
      const err=String(data.message||"").trim();
      return err?`${base}: ${err}`:base;
    }
    return t[stage] || String(data.message||stage||"");
  }
  async _ensureProgressSubscription(){
    if(this._progressUnsub) return this._progressUnsub;
    if(this._progressSubPromise) return this._progressSubPromise;
    const connection=this._hass?.connection;
    if(!connection?.subscribeEvents) return null;
    this._progressSubPromise=connection.subscribeEvents(
      (event)=>this._onStudioProgress(event),
      "govee_light_local_h1270_studio_progress"
    ).then((unsub)=>{this._progressUnsub=unsub;return unsub;})
      .catch((err)=>{this._progressSubPromise=null;console.warn("H1270 Studio progress subscription failed",err);return null;});
    return this._progressSubPromise;
  }
  _onStudioProgress(event){
    const data=event?.data||{};
    const upload=this._getUploadState();
    if(!upload.operationId || String(data.operation_id||"")!==upload.operationId)return;
    const stage=String(data.stage||"");
    const percent=Math.max(0,Math.min(100,Number(data.percent??upload.percent)||0));
    const outcome=stage==="failed"?"error":stage==="complete"?"success":"busy";
    this._setUploadProgress({
      visible:true,
      active:outcome==="busy",
      stage,
      percent,
      outcome,
      message:this._progressMessage(stage,data),
      details:data,
    });
  }
  _startUploadTimer(){
    if(this._uploadTimer)clearInterval(this._uploadTimer);
    this._uploadTimer=setInterval(()=>this._refreshUploadProgressDom(),250);
  }
  _stopUploadTimer(){
    if(this._uploadTimer){clearInterval(this._uploadTimer);this._uploadTimer=null;}
  }
  _setUploadProgress(update){
    const upload=this._getUploadState();
    Object.assign(upload,update);
    if(update.active===true && !upload.startedAt)upload.startedAt=Date.now();
    if(update.outcome==="success"||update.outcome==="error")this._stopUploadTimer();
    this._refreshUploadProgressDom();
  }
  _refreshUploadProgressDom(){
    const upload=this._getUploadState();
    const box=this._root?.querySelector("#uploadProgress");
    if(!box)return;
    box.classList.toggle("hidden",!upload.visible);
    box.classList.toggle("busy",upload.outcome==="busy");
    box.classList.toggle("success",upload.outcome==="success");
    box.classList.toggle("error",upload.outcome==="error");
    const msg=box.querySelector("#uploadMessage"); if(msg)msg.textContent=upload.message||"";
    const pct=box.querySelector("#uploadPercent"); if(pct)pct.textContent=`${Math.round(upload.percent)}%`;
    const bar=box.querySelector("#uploadProgressFill"); if(bar)bar.style.width=`${Math.max(0,Math.min(100,upload.percent))}%`;
    const track=box.querySelector(".progressTrack"); if(track)track.setAttribute("aria-valuenow",String(Math.round(upload.percent)));
    const elapsed=box.querySelector("#uploadElapsed");
    if(elapsed){
      const seconds=upload.startedAt?Math.max(0,(Date.now()-upload.startedAt)/1000):0;
      elapsed.textContent=`${this._progressStrings().elapsed}: ${seconds.toFixed(1)} s`;
    }
    const icon=box.querySelector("#uploadIcon");
    if(icon){
      icon.setAttribute("icon",upload.outcome==="success"?"mdi:check-circle":upload.outcome==="error"?"mdi:alert-circle":"mdi:loading");
      icon.classList.toggle("spin",upload.outcome==="busy");
    }
    this._root?.querySelectorAll('[data-action="sendLayers"]').forEach((button)=>button.classList.toggle("sending",upload.outcome==="busy"));
  }

  _render() {
    if (!this._root) return;
    const lights=this._lights(); const entity=this._activeEntity();
    this._root.innerHTML=`
<style>
:host{display:block;--studio-gap:14px;--studio-radius:18px;--studio-soft:color-mix(in srgb,var(--card-background-color) 88%,var(--primary-color) 12%);--studio-panel:color-mix(in srgb,var(--card-background-color) 96%,var(--primary-color) 4%);--studio-line:color-mix(in srgb,var(--divider-color) 78%,transparent)}
ha-card{overflow:hidden;border-radius:var(--ha-card-border-radius,16px);container-type:inline-size;container-name:studio-card}
.wrap{padding:18px;color:var(--primary-text-color);box-sizing:border-box;min-width:0}
.header{display:grid;grid-template-columns:minmax(0,1fr) minmax(220px,320px);gap:16px;align-items:center}
.title{font-size:22px;line-height:1.15;font-weight:700;letter-spacing:-.25px}
.sub{font-size:12px;color:var(--secondary-text-color);margin-top:5px}
.entity{width:100%;min-width:0;padding:10px 12px;border:1px solid var(--studio-line);border-radius:12px;background:var(--secondary-background-color);color:var(--primary-text-color);outline:none}
.entity:focus{border-color:var(--primary-color);box-shadow:0 0 0 2px color-mix(in srgb,var(--primary-color) 22%,transparent)}
.badges{display:flex;gap:7px;flex-wrap:wrap;margin:13px 0 14px}.badge{display:inline-flex;align-items:center;gap:5px;padding:5px 9px;border:1px solid var(--studio-line);border-radius:999px;background:var(--secondary-background-color);font-size:10.5px;font-weight:600;color:var(--secondary-text-color)}.badge strong{color:var(--primary-text-color);font-weight:700}
.tabs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:5px;margin:0 0 15px;padding:4px;background:var(--secondary-background-color);border-radius:13px}
.tab{border:0;background:transparent;color:var(--secondary-text-color);padding:9px 8px;border-radius:9px;cursor:pointer;transition:background .16s ease,color .16s ease,transform .16s ease}.tab:hover{background:color-mix(in srgb,var(--card-background-color) 55%,transparent);color:var(--primary-text-color)}.tab.active{background:var(--card-background-color);color:var(--primary-text-color);box-shadow:0 1px 5px rgba(0,0,0,.18);font-weight:700}
.panel{display:grid;gap:var(--studio-gap);min-width:0}
.section{border:1px solid var(--studio-line);border-radius:var(--studio-radius);padding:16px;background:var(--studio-panel);min-width:0;overflow:hidden}.section h3{margin:0;font-size:15px;line-height:1.25}.sectionHead{display:flex;gap:12px;align-items:flex-start;justify-content:space-between;margin-bottom:14px}.sectionTitle{display:grid;gap:4px;min-width:0}.sectionTitle .hint{margin:0}.transportPill{flex:none;padding:5px 8px;border-radius:999px;background:color-mix(in srgb,var(--primary-color) 14%,transparent);color:var(--primary-color);font-size:10.5px;font-weight:700;white-space:nowrap}
.hint{font-size:12px;line-height:1.45;color:var(--secondary-text-color);margin:0 0 10px}.protocol{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:10.5px}
.grid2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.controlGrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.field,.controlCard{display:grid;gap:7px;min-width:0;font-size:12px;color:var(--secondary-text-color)}.controlCard{padding:11px 12px;border:1px solid var(--studio-line);border-radius:13px;background:var(--card-background-color)}.controlHead{display:flex;align-items:center;justify-content:space-between;gap:10px}.controlLabel{font-size:11.5px;color:var(--secondary-text-color);min-width:0}.controlValue{font-size:11.5px;font-weight:700;color:var(--primary-text-color);white-space:nowrap}
input,select,textarea,button{font:inherit}input[type=text],input[type=number],select,textarea{box-sizing:border-box;width:100%;padding:9px 10px;border:1px solid var(--studio-line);border-radius:10px;background:var(--card-background-color);color:var(--primary-text-color);outline:none}input[type=text]:focus,input[type=number]:focus,select:focus,textarea:focus{border-color:var(--primary-color)}input[type=color]{width:42px;height:36px;border:1px solid var(--studio-line);border-radius:10px;background:var(--card-background-color);padding:3px;cursor:pointer}input[type=range]{width:100%;margin:1px 0 0;accent-color:var(--primary-color)}textarea{min-height:84px;resize:vertical}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.btn{border:1px solid var(--studio-line);background:var(--card-background-color);color:var(--primary-text-color);padding:9px 11px;border-radius:10px;cursor:pointer;transition:background .14s ease,border-color .14s ease,transform .14s ease}.btn:hover{background:var(--secondary-background-color)}.btn:active{transform:translateY(1px)}.btn.primary{background:var(--primary-color);color:var(--text-primary-color);border-color:var(--primary-color);font-weight:700}.btn.active{background:color-mix(in srgb,var(--primary-color) 15%,var(--card-background-color));border-color:var(--primary-color)}.btn.danger{color:var(--error-color)}.btn:disabled{opacity:.5;cursor:wait}.spacer{flex:1}
.editor{display:grid;grid-template-columns:minmax(250px,330px) minmax(0,1fr);gap:16px;align-items:start;min-width:0}.editorShell{display:grid;gap:18px;align-items:start;min-width:0}.canvasPane{display:grid;justify-items:center;min-width:0;width:100%}.drawWorkspace{display:grid;grid-template-columns:minmax(0,1fr);gap:10px;align-items:start;justify-items:center;width:100%;min-width:0}.paintToolbar{display:flex;flex-wrap:wrap;justify-content:center;align-items:center;gap:6px;width:min(100%,520px);min-width:0}.toolButton{position:relative;display:grid;place-items:center;width:42px;height:42px;box-sizing:border-box;padding:0;border:1px solid var(--studio-line);border-radius:11px;background:var(--card-background-color);color:var(--primary-text-color);cursor:pointer;transition:background .14s ease,border-color .14s ease,transform .14s ease}.toolButton:hover{background:var(--secondary-background-color);border-color:color-mix(in srgb,var(--primary-color) 55%,var(--studio-line))}.toolButton:active{transform:translateY(1px)}.toolButton.active{background:color-mix(in srgb,var(--primary-color) 15%,var(--card-background-color));border-color:var(--primary-color)}.toolButton.primary{background:var(--primary-color);border-color:var(--primary-color);color:var(--text-primary-color)}.toolButton ha-icon{--mdc-icon-size:21px}.toolBadge{position:absolute;right:-3px;bottom:-3px;min-width:15px;height:15px;padding:0 3px;display:grid;place-items:center;border-radius:999px;background:var(--primary-color);color:var(--text-primary-color);font-size:7.5px;font-weight:800;line-height:1;border:2px solid var(--studio-panel);box-sizing:content-box}.colorTool{overflow:hidden}.colorTool input[type=color]{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}.colorDot{width:20px;height:20px;border-radius:6px;border:1px solid rgba(255,255,255,.25);box-shadow:0 0 0 2px rgba(0,0,0,.15)}.toolbarDivider{width:1px;height:28px;background:var(--studio-line);margin:0 1px}.toolOptions{box-sizing:border-box;display:grid;gap:7px;width:min(100%,520px);padding:9px 11px;border:1px solid var(--studio-line);border-radius:12px;background:var(--secondary-background-color)}.toolOptions.hidden{display:none}.toolOptionsHead{display:flex;justify-content:space-between;gap:10px;align-items:center;font-size:11px}.toolOptionsLabel{color:var(--secondary-text-color)}.toolOptionsValue{font-weight:700;color:var(--primary-text-color);font-variant-numeric:tabular-nums}.toolOptions input[type=range]{width:100%;accent-color:var(--primary-color)}.toolOptions select,.toolOptions input[type=number]{box-sizing:border-box;width:100%;padding:8px 9px;border:1px solid var(--studio-line);border-radius:9px;background:var(--card-background-color);color:var(--primary-text-color)}.canvasStage{position:relative;width:min(100%,430px);aspect-ratio:1;margin-inline:auto}.canvasFrame{position:absolute;inset:0;box-sizing:border-box;border:1px solid var(--studio-line);border-radius:50%;overflow:hidden;background:#07090d;box-shadow:0 6px 22px rgba(0,0,0,.16),inset 0 0 0 1px rgba(255,255,255,.025)}.matrix{display:block;width:100%;height:100%;border-radius:50%;touch-action:none;cursor:crosshair;background:#07090d}.canvasStats{display:flex;justify-content:center;gap:6px;flex-wrap:wrap;margin-top:10px}.statChip{padding:4px 8px;border-radius:999px;background:var(--secondary-background-color);color:var(--secondary-text-color);font-size:10.5px}.statChip b{color:var(--primary-text-color)}
.overlayPanel{display:grid;gap:7px;padding:8px 9px;border:1px solid var(--studio-line);border-radius:14px;background:var(--card-background-color);box-shadow:0 4px 16px rgba(0,0,0,.12);min-width:0}.overlayPanel label,.overlayPanel .field{display:grid;gap:5px;font-size:11px;color:var(--secondary-text-color)}.overlayPanel select,.overlayPanel input[type=text],.overlayPanel input[type=number]{padding:7px 8px;font-size:11px}.overlayPanel input[type=color]{width:38px;height:34px}.overlayTitle{font-size:10px;font-weight:700;letter-spacing:.055em;text-transform:uppercase;color:var(--secondary-text-color)}.overlayRow{display:flex;gap:6px;align-items:center;flex-wrap:wrap}.overlayButtons{display:grid;gap:6px}.overlayButtons.two{grid-template-columns:repeat(2,minmax(0,1fr))}.overlayButtons .btn{padding:8px 7px;font-size:11px;min-width:0}.overlayPreview{display:flex;align-items:center;gap:7px;padding:8px 9px;border:1px solid var(--studio-line);border-radius:10px;background:var(--secondary-background-color);font-size:11px;color:var(--primary-text-color)}.overlayPreview input{margin:0;accent-color:var(--primary-color)}.protocolDetails{border:0;padding:0}.protocolDetails summary{font-size:11px;color:var(--secondary-text-color);font-weight:650;cursor:pointer;list-style-position:inside}.protocolDetails .hint{margin:8px 0 0;padding:9px 10px;border-radius:10px;background:var(--secondary-background-color)}
.actionBar{display:flex;gap:12px;align-items:center;margin-top:12px;padding-top:12px;border-top:1px solid var(--studio-line)}.actionBar .btn.primary{min-width:170px}.actionNote{font-size:11px;line-height:1.35;color:var(--secondary-text-color)}.toggleCard{display:grid;gap:7px;padding:11px 12px;border:1px solid var(--studio-line);border-radius:13px;background:var(--card-background-color);font-size:12px;color:var(--secondary-text-color)}.toggleLine{display:flex;align-items:center;gap:8px;color:var(--primary-text-color);font-size:11.5px}.toggleLine input{accent-color:var(--primary-color);margin:0}.advancedBlock{border:1px solid var(--studio-line);border-radius:14px;padding:11px 12px;background:var(--studio-panel)}.advancedBlock summary{cursor:pointer;font-weight:650;font-size:12px;color:var(--secondary-text-color)}.advancedBlock[open] summary{color:var(--primary-text-color)}
.seggrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}.seg{display:flex;gap:6px;align-items:center;padding:7px;border:1px solid var(--studio-line);border-radius:9px;font-size:11px}.seg input{width:34px;height:28px}.preview{width:min(100%,330px);aspect-ratio:1;background:#090b0f;border-radius:50%;display:block;margin:auto}.readout{display:flex;justify-content:space-between;font-size:11px;color:var(--secondary-text-color);margin-top:7px;width:min(100%,430px)}.value{font-weight:700;color:var(--primary-text-color)}
.uploadProgress{box-sizing:border-box;display:grid;gap:7px;width:min(100%,520px);padding:10px 12px;border:1px solid var(--studio-line);border-radius:12px;background:var(--secondary-background-color);transition:border-color .18s ease,background .18s ease}.uploadProgress.busy{border-color:color-mix(in srgb,var(--primary-color) 55%,var(--studio-line))}.uploadProgress.success{border-color:color-mix(in srgb,var(--success-color) 65%,var(--studio-line));background:color-mix(in srgb,var(--success-color) 8%,var(--secondary-background-color))}.uploadProgress.error{border-color:color-mix(in srgb,var(--error-color) 65%,var(--studio-line));background:color-mix(in srgb,var(--error-color) 8%,var(--secondary-background-color))}.uploadTop{display:grid;grid-template-columns:22px minmax(0,1fr) auto;gap:8px;align-items:center;font-size:11.5px}.uploadTop ha-icon{--mdc-icon-size:19px;color:var(--primary-color)}.uploadProgress.success .uploadTop ha-icon{color:var(--success-color)}.uploadProgress.error .uploadTop ha-icon{color:var(--error-color)}.uploadMessage{min-width:0;color:var(--primary-text-color);font-weight:600}.uploadPercent{font-variant-numeric:tabular-nums;color:var(--secondary-text-color)}.progressTrack{height:7px;overflow:hidden;border-radius:999px;background:color-mix(in srgb,var(--divider-color) 75%,transparent)}.progressFill{height:100%;width:0;border-radius:inherit;background:var(--primary-color);transition:width .2s ease}.uploadProgress.success .progressFill{background:var(--success-color)}.uploadProgress.error .progressFill{background:var(--error-color)}.uploadMeta{display:flex;justify-content:space-between;gap:10px;font-size:10px;color:var(--secondary-text-color)}.spin{animation:h1270spin .85s linear infinite}.toolButton.sending{border-color:var(--primary-color);box-shadow:0 0 0 2px color-mix(in srgb,var(--primary-color) 16%,transparent)}.toolButton.sending ha-icon{animation:h1270spin .85s linear infinite}@keyframes h1270spin{to{transform:rotate(360deg)}}
.status{margin-top:13px;padding:7px 10px;border:1px solid var(--studio-line);border-radius:10px;background:var(--secondary-background-color);font-size:11px;color:var(--secondary-text-color);white-space:pre-wrap;min-height:16px}.warn{color:var(--warning-color)}.ok{color:var(--success-color)}details{border-top:0}summary{cursor:pointer}.presetSelect{min-width:250px}.hidden{display:none!important}
@container studio-card (max-width:920px){.editor,.editorShell{grid-template-columns:1fr}.canvasStage{width:min(100%,420px)}.paintToolbar{width:min(100%,500px)}}
@container studio-card (max-width:700px){.wrap{padding:14px}.header{grid-template-columns:1fr}.entity{width:100%}.badges{margin-top:10px}.canvasStage{width:min(84cqi,360px)}.paintToolbar{width:min(92cqi,460px)}.controlGrid,.grid3{grid-template-columns:repeat(2,minmax(0,1fr))}.actionBar{align-items:stretch;flex-direction:column}.actionBar .btn.primary{width:100%;min-width:0}.section{padding:14px}}
@container studio-card (max-width:520px){.tabs{grid-template-columns:repeat(2,minmax(0,1fr))}.grid2,.grid3,.controlGrid{grid-template-columns:1fr}.seggrid{grid-template-columns:repeat(2,minmax(0,1fr))}.sectionHead{align-items:flex-start}.transportPill{display:none}.canvasStage{width:min(92cqi,330px)}.paintToolbar{width:min(94cqi,360px)}.toolButton{width:40px;height:40px}.toolbarDivider{display:none}}
</style>
<ha-card>
<div class="wrap">
  <div class="header"><div><div class="title">${h1270Esc(this._config.title||"H1270 Studio")}</div><div class="sub">${this._t("subtitle")}</div></div>
    <select id="entity" class="entity" aria-label="${this._t("entity")}">${lights.length?lights.map(x=>`<option value="${h1270Esc(x.entity_id)}" ${x.entity_id===entity?"selected":""}>${h1270Esc(x.name)}</option>`).join(""):`<option>${this._t("no_device")}</option>`}</select>
  </div>
  <div class="badges"><span class="badge"><strong>BLE-v2 · A4</strong><span>28×28 · 616 Main</span></span><span class="badge"><strong>Halo</strong><span>76 source coordinates</span></span></div>
  <div class="tabs">${[["layers",this._t("layers")],["tools",this._t("tools")]].map(([id,label])=>`<button class="tab ${this._s.tab===id?"active":""}" data-tab="${id}">${label}</button>`).join("")}</div>
  ${!entity?`<div class="section">${this._t("no_device")}</div>`:!this._deviceAvailable()?`<div class="section">${this._t(this._deviceStatusError?"status_unreachable":"device_unreachable")}</div>`:this._tabHtml()}
  <div id="status" class="status">${h1270Esc(this._status||this._t("status"))}</div>
</div></ha-card>`;
    this._rendered=true; this._bind(); this._paintCurrentCanvases();
  }

  _tabHtml(){ if(this._s.tab==="tools") return this._toolsHtml(); return this._layersHtml(); }

  _layersHtml(){
    const editLayer=this._s.editLayer||"primary", target=this._s.target||"both", paintColor=this._s.color||"#00d4ff", tool=this._s.tool||"paint";
    const currentLayer=editLayer.toUpperCase(), targetName=target==="main"?this._t("main"):target==="background"?this._t("background"):this._t("both");
    const targetBadge=target==="main"?"M":target==="background"?"BG":"ALL", layerBadge=editLayer==="primary"?"P":"A", upload=this._getUploadState();
    const cycleLabel=this._s.auxCycle>=1000?`${(this._s.auxCycle/1000).toFixed(this._s.auxCycle%1000?1:0)}s`:`${this._s.auxCycle}ms`;
    const iconButton=(action,icon,label,active=false,badge="",primary=false)=>`<button class="toolButton ${active?"active":""} ${primary?"primary":""}" data-action="${action}" title="${h1270Esc(label)}" aria-label="${h1270Esc(label)}"><ha-icon icon="${icon}"></ha-icon>${badge?`<span class="toolBadge">${h1270Esc(badge)}</span>`:""}</button>`;
    const motionOptions=()=>{
      const panel=this._motionPanel||"";
      if(panel==="primaryBrightness")return `<div class="toolOptions"><div class="toolOptionsHead"><span class="toolOptionsLabel">${this._t("primary_brightness")}</span><span class="toolOptionsValue"><span id="primaryBrightnessVal">${this._s.primaryBrightness}</span>%</span></div><input id="primaryBrightness" type="range" min="0" max="100" step="1" value="${this._s.primaryBrightness}"></div>`;
      if(panel==="auxEffect")return `<div class="toolOptions"><div class="toolOptionsHead"><span class="toolOptionsLabel">${this._t("aux_effect")}</span><span class="toolOptionsValue">${this._s.auxEffect}</span></div><select id="auxEffect">${H1270_AUX_EFFECTS.map(([v,n])=>`<option value="${v}" ${v===this._s.auxEffect?"selected":""}>${v} · ${n}</option>`).join("")}</select></div>`;
      if(panel==="auxBrightness")return `<div class="toolOptions"><div class="toolOptionsHead"><span class="toolOptionsLabel">${this._t("aux_brightness")}</span><span class="toolOptionsValue"><span id="auxBrightnessVal">${this._s.auxBrightness}</span>%</span></div><input id="auxBrightness" type="range" min="0" max="100" step="1" value="${this._s.auxBrightness}"></div>`;
      if(panel==="auxSpeed")return `<div class="toolOptions"><div class="toolOptionsHead"><span class="toolOptionsLabel">${this._t("aux_speed")}</span><span class="toolOptionsValue"><span id="auxSpeedVal">${this._s.auxSpeed}</span></span></div><input id="auxSpeed" type="range" min="0" max="100" step="1" value="${this._s.auxSpeed}"></div>`;
      if(panel==="auxCycle")return `<div class="toolOptions"><div class="toolOptionsHead"><span class="toolOptionsLabel">${this._t("aux_cycle")}</span><span class="toolOptionsValue">${cycleLabel}</span></div><input id="auxCycle" type="number" min="250" max="10000" step="50" value="${this._s.auxCycle}"></div>`;
      return "";
    };
    return `<div class="panel"><div class="section"><div class="sectionHead"><div class="sectionTitle"><h3>${this._t("pixel_editor")}</h3><p class="hint">${this._t("govee_geometry")}</p></div><span class="transportPill">BLE-v2 · A4 · UI 14.49</span></div><div class="editorShell"><div class="canvasPane"><div class="drawWorkspace">
      <div class="paintToolbar" role="toolbar" aria-label="${this._t("pixel_editor")}">
        <label class="toolButton colorTool" title="Color" aria-label="Color"><span class="colorDot" style="background:${h1270Esc(paintColor)}"></span><input id="paintColor" type="color" value="${paintColor}" aria-label="Color"></label>
        ${iconButton("toolPaint","mdi:brush",this._t("paint"),tool==="paint")}${iconButton("toolErase","mdi:eraser",this._t("erase"),tool==="erase")}
        <span class="toolbarDivider"></span>${iconButton("clearLayer","mdi:delete-sweep-outline",`${this._t("clear")} ${currentLayer}`)}${iconButton("fillLayer","mdi:format-color-fill",`${this._t("fill")} ${currentLayer}`)}${iconButton("copyLayer","mdi:content-copy",this._t("draw_copy"))}
        <span class="toolbarDivider"></span>${iconButton("cycleTarget","mdi:bullseye-arrow",`${this._t("draw_target")}: ${targetName}`,false,targetBadge)}${iconButton("toggleLayer","mdi:layers-outline",`${this._t("draw_layer")}: ${currentLayer}`,false,layerBadge)}${iconButton("togglePreview",this._s.preview?"mdi:eye":"mdi:eye-off",this._t("draw_preview"),this._s.preview)}
        <span class="toolbarDivider"></span>${iconButton("motionPrimaryBrightness","mdi:brightness-6",this._t("primary_brightness"),this._motionPanel==="primaryBrightness",`${this._s.primaryBrightness}%`)}${iconButton("motionAuxEffect","mdi:animation-play-outline",this._t("aux_effect"),this._motionPanel==="auxEffect",`E${this._s.auxEffect}`)}${iconButton("motionAuxBrightness","mdi:brightness-percent",this._t("aux_brightness"),this._motionPanel==="auxBrightness",`${this._s.auxBrightness}%`)}${iconButton("motionAuxSpeed","mdi:speedometer",this._t("aux_speed"),this._motionPanel==="auxSpeed",`${this._s.auxSpeed}`)}${iconButton("motionAuxCycle","mdi:timer-outline",this._t("aux_cycle"),this._motionPanel==="auxCycle",cycleLabel)}
        <span class="toolbarDivider"></span>${iconButton("addFrame","mdi:animation-plus-outline",this._t("add_frame"),false,String(this._frames.length))}${iconButton("removeFrame","mdi:animation-minus-outline",this._t("remove_frame"),false,String(this._frames.length))}${iconButton("sendFrames","mdi:movie-play-outline",this._t("send_frames"),false,String(Math.max(1,this._frames.length)))}
        <span class="toolbarDivider"></span>${iconButton("pickMedia","mdi:image-plus-outline",this._t("media"))}${iconButton("togglePreblank",this._s.preblank?"mdi:lightbulb-off-outline":"mdi:lightbulb-outline",this._t("preblank"),this._s.preblank,this._s.preblank?"CLR":"KEEP")}
        ${iconButton("toggleDrawUnavailable","mdi:lightbulb-off-outline",this._t("draw_unavailable"),this._drawUnavailable,"HA")}${iconButton("toggleDrawMode",this._drawMode?"mdi:exit-to-app":"mdi:draw",this._drawMode?this._t("exit_draw"):this._t("draw_mode"),this._drawMode,this._drawMode?"ON":"AUTO")}
        <span class="toolbarDivider"></span>${iconButton("sendLayers","mdi:send",this._t("draw_send"),false,"",true)}
      </div><input id="mediaFile" type="file" accept="image/*,.gif" hidden>${motionOptions()}
      <div id="uploadProgress" class="uploadProgress ${upload.visible?"":"hidden"} ${upload.outcome||"idle"}"><div class="uploadTop"><ha-icon id="uploadIcon" class="${upload.outcome==="busy"?"spin":""}" icon="${upload.outcome==="success"?"mdi:check-circle":upload.outcome==="error"?"mdi:alert-circle":"mdi:loading"}"></ha-icon><span id="uploadMessage" class="uploadMessage">${h1270Esc(upload.message||this._progressStrings().queued)}</span><strong id="uploadPercent" class="uploadPercent">${Math.round(upload.percent||0)}%</strong></div><div class="progressTrack" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(upload.percent||0)}"><div id="uploadProgressFill" class="progressFill" style="width:${Math.max(0,Math.min(100,upload.percent||0))}%"></div></div><div class="uploadMeta"><span id="uploadElapsed">${this._progressStrings().elapsed}: ${upload.startedAt?((Date.now()-upload.startedAt)/1000).toFixed(1):"0.0"} s</span><span>${this._progressStrings().transport}</span></div></div>
      <div class="canvasStage"><div class="canvasFrame"><canvas id="matrix" class="matrix" width="430" height="430"></canvas></div></div></div><div class="canvasStats"><span class="statChip">${this._t("logical")}</span><span class="statChip"><b>${this._t("physical_main")}</b></span><span class="statChip"><b>${this._t("halo_pixels")}</b></span></div></div><details class="protocolDetails"><summary>${this._t("protocol_details")}</summary><p class="hint protocol">${this._t("layer_protocol_hint")}</p></details></div></div></div>`;
  }


  _toolsHtml(){
    const aiOptions=this._llmEntities.map(e=>{const id=String(e.entity_id||e.id||e);return `<option value="${h1270Esc(id)}" ${id===this._s.aiEntity?"selected":""}>${h1270Esc(e.name||id)}</option>`;}).join("");
    const imageOptions=this._imageTasks.map(e=>{const id=String(e.entity_id||e.id||e);return `<option value="${h1270Esc(id)}" ${id===this._s.imageTask?"selected":""}>${h1270Esc(e.name||id)}</option>`;}).join("");
    const syncStatus=this._screenSyncStatus==="receiving_video"?this._t("receiving_video"):this._screenSyncStatus==="waiting_for_video"?this._t("waiting_video"):this._screenSyncStatus==="starting"?this._t("starting_sync"):this._screenSyncStatus==="error"?this._t("sync_error"):this._t("sync_stopped");
    return `<div class="panel"><div class="tabs" style="grid-template-columns:repeat(4,1fr);margin:0">${[["text",this._t("text")],["presets",this._t("presets")],["ai",this._t("ai")],["sync",this._t("sync")]].map(([id,l])=>`<button class="tab ${this._s.toolSection===id?"active":""}" data-tooltab="${id}">${l}</button>`).join("")}</div>
      ${this._s.toolSection==="text"?`<div class="section"><h3>Pixel text</h3><p class="hint">Deterministic 28×28 renderer. Static or multi-frame scrolling animation.</p><label class="field">Text<input id="textValue" type="text" value="${h1270Esc(this._s.text)}"></label><div class="grid3"><label class="field">Mode<select id="textMode"><option value="static" ${this._s.textMode==="static"?"selected":""}>Static</option><option value="scroll" ${this._s.textMode==="scroll"?"selected":""}>Scrolling</option></select></label><label class="field">Font<select id="textFont"><option value="pixel_5x7" ${this._s.textFont==="pixel_5x7"?"selected":""}>Pixel 5×7</option><option value="compact_3x5" ${this._s.textFont==="compact_3x5"?"selected":""}>Compact 3×5</option></select></label><label class="field">Style<select id="textStyle"><option value="normal">Normal</option><option value="bold" ${this._s.textStyle==="bold"?"selected":""}>Bold</option><option value="outline" ${this._s.textStyle==="outline"?"selected":""}>Outline</option></select></label><label class="field">Scale<input id="textScale" type="number" min="1" max="3" value="${this._s.textScale}"></label><label class="field">Text color<input id="textColor" type="color" value="${this._s.textColor}"></label><label class="field">Background<input id="textBg" type="color" value="${this._s.textBg}"></label><label class="field">Alignment<select id="textAlign"><option value="left">Left</option><option value="center" ${this._s.textAlign==="center"?"selected":""}>Center</option><option value="right" ${this._s.textAlign==="right"?"selected":""}>Right</option></select></label><label class="field">Scroll direction<select id="textDirection"><option value="left">Left</option><option value="right" ${this._s.textDirection==="right"?"selected":""}>Right</option></select></label><label class="field">Seconds/pass<input id="textSeconds" type="number" min="1" max="6" step=".25" value="${this._s.textSeconds}"></label><label class="field">Letter spacing<input id="textSpacing" type="number" min="0" max="3" value="${this._s.textSpacing}"></label></div><div class="row" style="margin-top:10px"><button class="btn primary" data-action="sendText">Apply text to ${h1270Esc(this._s.target)}</button></div></div>`:""}
      ${this._s.toolSection==="presets"?`<div class="section"><h3>Built-in presets</h3><div class="row"><select id="preset" class="presetSelect">${H1270_PRESETS.map(([id,name,cat,anim])=>`<option value="${id}" ${id===this._s.preset?"selected":""}>${cat} · ${name}${anim?" · animated":""}</option>`).join("")}</select><select id="presetTarget"><option value="main" ${this._s.presetTarget==="main"?"selected":""}>Main</option><option value="background" ${this._s.presetTarget==="background"?"selected":""}>Background</option><option value="both" ${this._s.presetTarget==="both"?"selected":""}>Both</option></select><button class="btn primary" data-action="sendPreset">Apply preset</button></div></div>`:""}
      ${this._s.toolSection==="ai"?`<div class="section"><h3>AI artwork</h3><p class="hint">Text LLM generates validated pixel code; optional Home Assistant AI Task image generation is preserved.</p><label class="field">Prompt<textarea id="aiPrompt">${h1270Esc(this._s.aiPrompt)}</textarea></label><div class="grid3"><label class="field">Method<select id="aiMethod"><option value="pixel" ${this._s.aiMethod==="pixel"?"selected":""}>Text LLM → pixels</option><option value="image" ${this._s.aiMethod==="image"?"selected":""}>AI Task → image</option></select></label><label class="field">LLM<select id="aiEntity"><option value="auto">Preferred / auto</option>${aiOptions}</select></label><label class="field">Image task<select id="imageTask"><option value="auto">Preferred / auto</option>${imageOptions}</select></label><label class="field">Pixel output<select id="aiMode"><option value="static">Static</option><option value="animation" ${this._s.aiMode==="animation"?"selected":""}>Animation</option></select></label><label class="field">Frames<input id="aiFrames" type="number" min="2" max="12" value="${this._s.aiFrames}"></label></div><div class="row" style="margin-top:10px"><button class="btn primary" data-action="sendAi">Generate & apply</button></div></div>`:""}
      ${this._s.toolSection==="sync"?`<div class="section"><div class="sectionHead"><div class="sectionTitle"><h3>${this._t("sync_entities")}</h3><p class="hint">Screen Sync entities and settings grouped in one place.</p></div><span class="transportPill">${h1270Esc(syncStatus)}</span></div><div class="controlGrid"><div class="controlCard"><div class="controlHead"><span class="controlLabel">Screen Sync</span><span class="controlValue">${this._screenSync?"ON":"OFF"}</span></div><button class="btn ${this._screenSync?"active":""}" data-action="toggleScreenSync">${this._screenSync?"Stop":"Start"} Screen Sync</button></div><div class="controlCard"><div class="controlHead"><span class="controlLabel">${this._t("sync_auto")}</span><span class="controlValue">${this._syncAutoStart?"ON":"OFF"}</span></div><button class="btn ${this._syncAutoStart?"active":""}" data-action="toggleSyncAuto">${this._syncAutoStart?"On":"Off"}</button></div><div class="controlCard"><div class="controlHead"><span class="controlLabel">${this._t("sync_unavailable")}</span><span class="controlValue">${this._syncUnavailable?"ON":"OFF"}</span></div><button class="btn ${this._syncUnavailable?"active":""}" data-action="toggleSyncUnavailable">${this._syncUnavailable?"On":"Off"}</button></div><label class="controlCard"><span class="controlLabel">UDP port</span><input id="screenSyncPort" type="number" min="1024" max="65535" value="${this._s.screenSyncPort}"></label><label class="controlCard"><span class="controlLabel">FPS</span><input id="screenSyncFps" type="number" min="1" max="15" value="${this._s.screenSyncFps}"></label></div><div class="row" style="margin-top:10px"><button class="btn primary" data-action="saveSyncConfig">${this._t("sync_save")}</button></div></div>`:""}
    </div>`;
  }

  _bind(){
    const q=(s)=>this._root.querySelector(s);
    q("#entity")?.addEventListener("change",e=>this._switchEntity(e.target.value));
    this._root.querySelectorAll("[data-tab]").forEach(b=>b.addEventListener("click",()=>{this._s.tab=b.dataset.tab; this._render();}));
    this._root.querySelectorAll("[data-tooltab]").forEach(b=>b.addEventListener("click",()=>{this._s.toolSection=b.dataset.tooltab; if(this._s.toolSection==="ai") this._loadAi(); this._render();}));
    const bind=(id,key,convert=v=>v,rerender=false)=>q(`#${id}`)?.addEventListener("change",e=>{this._s[key]=convert(e.target.type==="checkbox"?e.target.checked:e.target.value); if(rerender)this._render(); else this._paintCurrentCanvases();});
    bind("target","target",String,true); bind("editLayer","editLayer",String,true); bind("paintColor","color",String,true); bind("preview","preview",Boolean);
    bind("primaryBrightness","primaryBrightness",Number); bind("auxEffect","auxEffect",Number); bind("auxBrightness","auxBrightness",Number); bind("auxSpeed","auxSpeed",Number); bind("auxCycle","auxCycle",Number); bind("preblank","preblank",Boolean);
    bind("screenSyncPort","screenSyncPort",Number); bind("screenSyncFps","screenSyncFps",Number);
    bind("textValue","text",String); bind("textMode","textMode",String); bind("textFont","textFont",String); bind("textStyle","textStyle",String); bind("textScale","textScale",Number); bind("textColor","textColor",String); bind("textBg","textBg",String); bind("textAlign","textAlign",String); bind("textDirection","textDirection",String); bind("textSeconds","textSeconds",Number); bind("textSpacing","textSpacing",Number);
    bind("preset","preset",String); bind("presetTarget","presetTarget",String); bind("aiPrompt","aiPrompt",String); bind("aiMethod","aiMethod",String); bind("aiEntity","aiEntity",String); bind("imageTask","imageTask",String); bind("aiMode","aiMode",String); bind("aiFrames","aiFrames",Number);
    this._root.querySelectorAll("[data-action]").forEach(b=>b.addEventListener("click",()=>this._run(()=>this._do(b.dataset.action))));
    q("#mediaFile")?.addEventListener("change",e=>this._run(()=>this._handleMediaFile(e.target.files?.[0])));
    const c=q("#matrix"); if(c){
      c.addEventListener("pointerdown",e=>{e.preventDefault();this._drawing=true;this._pointer=e.pointerId;c.setPointerCapture?.(e.pointerId);this._paintPointer(e);});
      c.addEventListener("pointermove",e=>{if(this._drawing&&e.pointerId===this._pointer)this._paintPointer(e);});
      const stop=e=>{if(e.pointerId===this._pointer){this._drawing=false;this._pointer=null;}}; c.addEventListener("pointerup",stop);c.addEventListener("pointercancel",stop);
    }
    ["primaryBrightness","auxBrightness","auxSpeed"].forEach(id=>q(`#${id}`)?.addEventListener("input",e=>{this._s[id]=Number(e.target.value); const v=q(`#${id}Val`); if(v)v.textContent=e.target.value;}));
  }

  async _switchEntity(next){if(this._selected===next)return;this._screenSync=false;this._screenSyncStatus="stopped";this._selected=String(next||"");this._render();}

  _paintPointer(e){
    const c=this._root.querySelector("#matrix"); if(!c)return; const r=c.getBoundingClientRect(); const px=(e.clientX-r.left)*430/r.width, py=(e.clientY-r.top)*430/r.height;
    const ox=75,oy=75,cell=10; let gx=Math.floor((px-ox)/cell), gy=Math.floor((py-oy)/cell), coord=null;
    if(gx>=0&&gx<28&&gy>=0&&gy<28&&this._isActive(gx,gy) && (this._s.target!=="background"||this._isPerim(gx,gy)))coord=[gx,gy];
    if(!coord&&this._s.target!=="main"){
      const dx=px-215,dy=py-215,dist=Math.hypot(dx,dy); if((dist>167&&dist<187)||(dist>189&&dist<209)){let a=Math.atan2(dy,dx);if(a<0)a+=Math.PI*2;coord=this._perim.reduce((best,p)=>{let d=Math.abs(this._angle(p[0],p[1])-a);d=Math.min(d,Math.PI*2-d);return !best||d<best[0]?[d,p]:best;},null)?.[1]||null;}
    }
    if(!coord)return;const [x,y]=coord,grid=this._s.editLayer==="primary"?this._primary:this._aux;grid[y][x]=this._s.tool==="erase"?"#000000":this._s.color;this._paintMatrix();
  }

  _composite(x,y){ const a=this._aux[y][x]; return a.toLowerCase()!=="#000000"?a:this._primary[y][x]; }
  _paintMatrix(){
    const c=this._root.querySelector("#matrix");if(!c)return;const ctx=c.getContext("2d"),grid=this._s.editLayer==="primary"?this._primary:this._aux;
    const visible=(x,y)=>this._s.preview?this._composite(x,y):grid[y][x], displayColor=(hex,fallback="#f7f7f7")=>String(hex||"#000000").toLowerCase()==="#000000"?fallback:hex;
    ctx.clearRect(0,0,430,430);ctx.fillStyle="#74777b";ctx.fillRect(0,0,430,430);
    const drawRing=(radius,width)=>{const step=Math.PI*2/this._perim.length;this._perim.forEach(([x,y],i)=>{const a=this._angle(x,y),col=displayColor(visible(x,y),"#f7f7f7");ctx.beginPath();ctx.strokeStyle=col;ctx.lineWidth=width;ctx.arc(215,215,radius,a-step*.43,a+step*.43);ctx.stroke();ctx.beginPath();ctx.strokeStyle="rgba(0,0,0,.24)";ctx.lineWidth=.8;ctx.arc(215,215,radius,a-step*.43,a+step*.43);ctx.stroke();});};
    if(this._s.target!=="main"){drawRing(199,13);drawRing(177,13);}
    ctx.fillStyle="#f7f7f7";ctx.beginPath();ctx.arc(215,215,151,0,Math.PI*2);ctx.fill();
    const ox=75,oy=75,cell=10;
    for(let y=0;y<28;y++)for(let x=0;x<28;x++){if(!this._isActive(x,y))continue;const usable=this._s.target!=="background"||this._isPerim(x,y);const col=usable?displayColor(visible(x,y),"#f7f7f7"):"#c6c8ca";ctx.fillStyle=col;ctx.fillRect(ox+x*cell+.5,oy+y*cell+.5,cell-1,cell-1);ctx.strokeStyle="rgba(0,0,0,.68)";ctx.lineWidth=.8;ctx.strokeRect(ox+x*cell+.5,oy+y*cell+.5,cell-1,cell-1);}
  }
  _paintCurrentCanvases(){this._paintMatrix();}

  _serialize(grid){const c=document.createElement("canvas");c.width=28;c.height=28;const ctx=c.getContext("2d",{alpha:false});ctx.fillStyle="#000";ctx.fillRect(0,0,28,28);for(let y=0;y<28;y++)for(let x=0;x<28;x++){if(this._isActive(x,y)){ctx.fillStyle=grid[y][x];ctx.fillRect(x,y,1,1);}}return c.toDataURL("image/png");}
  async _call(service,data){if(!this._hass)throw new Error("Home Assistant is not ready");const res=await this._hass.callWS({type:"call_service",domain:"govee_light_local",service,service_data:data,return_response:true});return res?.response??res;}
  async _run(fn){if(this._busy)return;this._busy=true;this._root.querySelectorAll("[data-action]").forEach(b=>b.disabled=true);try{await fn();}catch(e){this._setStatus(`Failed: ${e?.message||e}`);}finally{this._busy=false;this._root.querySelectorAll("[data-action]").forEach(b=>b.disabled=false);this._refreshDeviceStatus();}}
  _setStatus(s){this._status=String(s||"");const el=this._root.querySelector("#status");if(el)el.textContent=this._status;}

  async _do(action){
    if(action==="toolPaint"){this._s.tool="paint";this._render();return;} if(action==="toolErase"){this._s.tool="erase";this._render();return;}
    if(action==="cycleTarget"){const order=["both","main","background"];const i=order.indexOf(this._s.target);this._s.target=order[(i+1)%order.length];this._render();return;}
    if(action==="toggleLayer"){this._s.editLayer=this._s.editLayer==="primary"?"aux":"primary";this._render();return;}
    if(action==="togglePreview"){this._s.preview=!this._s.preview;this._render();return;}
    const motionActions={motionPrimaryBrightness:"primaryBrightness",motionAuxEffect:"auxEffect",motionAuxBrightness:"auxBrightness",motionAuxSpeed:"auxSpeed",motionAuxCycle:"auxCycle"};
    if(motionActions[action]){this._motionPanel=this._motionPanel===motionActions[action]?"":motionActions[action];this._render();return;}
    if(action==="togglePreblank"){this._s.preblank=!this._s.preblank;this._render();return;}
    if(action==="pickMedia"){this._root.querySelector("#mediaFile")?.click();return;}
    if(action==="toggleDrawUnavailable"){const value=!this._drawUnavailable;const r=await this._call("h1270_draw_mode_config",{entity_id:this._activeEntity(),lights_unavailable:value});this._drawUnavailable=Boolean(r?.lights_unavailable);this._setStatus(`Draw mode HA availability option ${this._drawUnavailable?"enabled":"disabled"}.`);this._render();return;}
    if(action==="toggleDrawMode"){if(!this._drawMode){this._setStatus("Draw mode starts automatically after a verified scene/image/frame send.");return;}const r=await this._call("h1270_draw_mode",{entity_id:this._activeEntity(),enabled:false});if(r?.success===false)throw new Error(JSON.stringify(r));this._drawMode=Boolean(r?.draw_mode_active);this._setStatus("Draw mode exited; retained normal lamp state restored.");this._render();return;}
    if(action==="clearLayer"||action==="fillLayer"){const g=this._s.editLayer==="primary"?this._primary:this._aux;const val=action==="clearLayer"?"#000000":this._s.color;for(let y=0;y<28;y++)for(let x=0;x<28;x++)if(this._isActive(x,y)&&(this._s.target!=="background"||this._isPerim(x,y)))g[y][x]=val;this._paintMatrix();return;}
    if(action==="copyLayer"){const src=this._s.editLayer==="primary"?this._primary:this._aux,dst=this._s.editLayer==="primary"?this._aux:this._primary;for(let y=0;y<28;y++)for(let x=0;x<28;x++)dst[y][x]=src[y][x];this._paintMatrix();return;}
    if(action==="sendLayers"){
      await this._ensureProgressSubscription();
      const operationId=globalThis.crypto?.randomUUID?.()||`h1270-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const upload=this._getUploadState();
      Object.assign(upload,{visible:true,active:true,operationId,stage:"queued",percent:1,outcome:"busy",startedAt:Date.now(),message:this._progressMessage("queued"),details:{}});
      this._startUploadTimer();this._refreshUploadProgressDom();
      this._setStatus(this._progressMessage("queued"));
      try{
        const r=await this._call("h1270_apply_layers",{entity_id:this._activeEntity(),operation_id:operationId,primary_data_url:this._serialize(this._primary),aux_data_url:this._serialize(this._aux),target_zone:this._s.target,primary_brightness:this._s.primaryBrightness,aux_effect:this._s.auxEffect,aux_speed:this._s.auxSpeed,aux_brightness:this._s.auxBrightness,aux_cycle_ms:this._s.auxCycle,preblank:this._s.preblank,name:"studio-scene"});
        const verified=r?.success===true&&r?.a4_ack_authenticated===true&&r?.activation_ack_authenticated===true;
        if(!verified)throw new Error(r?.error||`Lamp verification incomplete (A4 ack=${Boolean(r?.a4_ack_authenticated)}, activation ack=${Boolean(r?.activation_ack_authenticated)})`);
        this._drawMode=Boolean(r?.draw_mode?.active??true);
        this._setUploadProgress({visible:true,active:false,stage:"complete",percent:100,outcome:"success",message:this._progressMessage("complete",r),details:r});
        this._setStatus(`${this._progressMessage("complete")} · ${this._s.target}`);
      }catch(e){
        const current=this._getUploadState();
        this._setUploadProgress({visible:true,active:false,stage:"failed",percent:current.percent||0,outcome:"error",message:this._progressMessage("failed",{message:e?.message||String(e)}),details:{error:e?.message||String(e)}});
        throw e;
      }
      return;
    }
    if(action==="addFrame"){this._frames.push(this._serialize(this._primary));this._setStatus(`Saved PRIMARY frame ${this._frames.length}.`);this._render();return;} if(action==="removeFrame"){this._frames.pop();this._render();return;} if(action==="sendFrames"){const frames=this._frames.length?[...this._frames]:[this._serialize(this._primary)];this._setStatus(`Uploading ${frames.length} frame(s)…`);const r=await this._call("h1270_apply_canvas_animation",{entity_id:this._activeEntity(),frames,target_zone:this._s.target,name:"studio-frames"});if(r?.success===false)throw new Error(r.error||JSON.stringify(r));this._drawMode=Boolean(r?.draw_mode?.active??true);this._setStatus(`A4 animation applied · ${frames.length} frame(s).`);this._render();return;}
    if(action==="toggleSyncAuto"){const r=await this._call("h1270_screen_sync_config",{entity_id:this._activeEntity(),auto_start:!this._syncAutoStart});this._syncAutoStart=Boolean(r?.auto_start);this._render();return;}
    if(action==="toggleSyncUnavailable"){const r=await this._call("h1270_screen_sync_config",{entity_id:this._activeEntity(),lights_unavailable:!this._syncUnavailable});this._syncUnavailable=Boolean(r?.lights_unavailable);this._render();return;}
    if(action==="saveSyncConfig"){const r=await this._call("h1270_screen_sync_config",{entity_id:this._activeEntity(),port:this._s.screenSyncPort,fps:this._s.screenSyncFps});this._s.screenSyncPort=Number(r?.port||this._s.screenSyncPort);this._s.screenSyncFps=Number(r?.fps||this._s.screenSyncFps);this._setStatus(`Screen Sync settings saved · UDP ${this._s.screenSyncPort} · ${this._s.screenSyncFps} FPS.`);return;}
    if(action==="toggleScreenSync"){if(this._screenSync){const r=await this._call("h1270_screen_sync_stop",{entity_id:this._activeEntity()});if(r?.success===false)throw new Error(r.error||JSON.stringify(r));this._screenSync=false;this._screenSyncStatus="stopped";}else{const r=await this._call("h1270_screen_sync_start",{entity_id:this._activeEntity(),port:this._s.screenSyncPort});if(r?.success===false)throw new Error(r.error||JSON.stringify(r));this._screenSync=true;this._screenSyncStatus=String(r?.status||"waiting_for_video");}this._setStatus(`Screen Sync ${this._screenSync?"armed":"stopped"}${this._screenSync?` on UDP ${this._s.screenSyncPort}`:""}.`);this._render();return;}
    if(action==="sendText"){if(!this._s.text.trim())throw new Error("Enter text first");const r=await this._call("h1270_apply_text",{entity_id:this._activeEntity(),text:this._s.text,target_zone:this._s.target,mode:this._s.textMode,font:this._s.textFont,scale:this._s.textScale,style:this._s.textStyle,text_color:this._s.textColor,background_color:this._s.textBg,alignment:this._s.textAlign,scroll_direction:this._s.textDirection,scroll_seconds:this._s.textSeconds,letter_spacing:this._s.textSpacing});if(r?.success===false)throw new Error(r.error||JSON.stringify(r));this._drawMode=Boolean(r?.draw_mode?.active??true);this._setStatus(`Text applied · ${this._s.textMode}.`);this._render();return;}
    if(action==="sendPreset"){const r=await this._call("h1270_apply_preset",{entity_id:this._activeEntity(),preset_id:this._s.preset,target_zone:this._s.presetTarget});if(r?.success===false)throw new Error(r.error||JSON.stringify(r));this._drawMode=Boolean(r?.draw_mode?.active??true);this._setStatus(`Preset ${r?.preset_name||this._s.preset} applied.`);this._render();return;}
    if(action==="sendAi"){await this._generateAi();return;}
  }

  async _handleMediaFile(file){
    if(!file)return;if(file.size>2*1024*1024)throw new Error("Image/GIF exceeds 2 MiB");
    const dataUrl=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result||""));reader.onerror=()=>reject(reader.error||new Error("Could not read file"));reader.readAsDataURL(file);});
    this._setStatus(`Uploading ${file.name}…`);const r=await this._call("h1270_apply_media",{entity_id:this._activeEntity(),media_data_url:dataUrl,target_zone:this._s.target,name:file.name,fit:"contain",preblank:this._s.preblank});if(r?.success===false)throw new Error(r.error||JSON.stringify(r));this._drawMode=Boolean(r?.draw_mode?.active??true);const count=Number(r?.media?.uploaded_frame_count||1);this._setStatus(`${file.name} applied · ${count>1?`${count} frames`:"static image"}.`);this._render();
  }


  async _loadAi(){if(this._aiLoaded||!this._hass)return;try{const r=await this._call("h1270_get_llm_entities",{});const all=Array.isArray(r?.entities)?r.entities:[];this._llmEntities=all;this._imageTasks=all.filter(x=>Boolean(x.supports_generate_image));this._hasImageService=Boolean(r?.ai_image_action_available);this._aiLoaded=true;if(this._s.tab==="tools"&&this._s.toolSection==="ai")this._render();}catch(e){this._aiLoaded=true;this._setStatus(`AI discovery failed: ${e?.message||e}`);}}
  async _generateAi(){if(!this._s.aiPrompt.trim())throw new Error("Enter an AI prompt first");if(this._s.aiMethod==="image"){await this._generateImage();return;}this._setStatus("Generating validated 28×28 pixel program…");const r=await this._call("h1270_generate_llm_art",{entity_id:this._activeEntity(),prompt:this._s.aiPrompt,llm_entity:this._s.aiEntity,animated:this._s.aiMode==="animation",frame_count:this._s.aiFrames,target_zone:this._s.target});if(!r||r.success!==true)throw new Error(r?.error||"LLM generation failed");this._drawMode=Boolean(r?.draw_mode?.active??true);this._setStatus(`AI pixel art applied${r?.generated_art?.title?` · ${r.generated_art.title}`:""}.`);this._render();}
  async _generateImage(){if(!this._hasImageService)throw new Error("Home Assistant ai_task.generate_image is not available");this._setStatus("Generating image with AI Task…");const d={task_name:"Govee H1270 Studio image",instructions:`${this._s.aiPrompt}\nCreate a bold centered image recognizable at 28x28 pixels. Use high contrast and simple shapes.`};if(this._s.imageTask&&this._s.imageTask!=="auto")d.entity_id=this._s.imageTask;const res=await this._hass.callWS({type:"call_service",domain:"ai_task",service:"generate_image",service_data:d,return_response:true});const g=res?.response??res;let url=g?.url;if(!url&&g?.media_source_id){const rr=await this._hass.callWS({type:"media_source/resolve_media",media_content_id:g.media_source_id,expires:3600});url=rr?.url;}if(!url)throw new Error("AI Task returned no image URL");const fr=await fetch(url,{credentials:"same-origin"});if(!fr.ok)throw new Error(`Image fetch HTTP ${fr.status}`);const bmp=await createImageBitmap(await fr.blob());const c=document.createElement("canvas");c.width=28;c.height=28;const ctx=c.getContext("2d",{alpha:false});ctx.fillStyle="#000";ctx.fillRect(0,0,28,28);const side=Math.min(bmp.width,bmp.height),sx=(bmp.width-side)/2,sy=(bmp.height-side)/2;ctx.drawImage(bmp,sx,sy,side,side,0,0,28,28);bmp.close?.();const r=await this._call("h1270_apply_layers",{entity_id:this._activeEntity(),primary_data_url:c.toDataURL("image/png"),aux_data_url:this._serialize(h1270Grid()),target_zone:this._s.target,primary_brightness:100,aux_effect:11,aux_speed:0,aux_brightness:100,aux_cycle_ms:10000,name:"ai-image"});if(r?.success===false)throw new Error(r.error||JSON.stringify(r));this._drawMode=Boolean(r?.draw_mode?.active??true);this._setStatus("AI image generated and applied as PRIMARY.");this._render();}

  disconnectedCallback(){
    if(this._deviceTimer){clearInterval(this._deviceTimer);this._deviceTimer=null;}
    this._deviceRequest=null;
    if(this._uploadTimer){clearInterval(this._uploadTimer);this._uploadTimer=null;}
    const unsub=this._progressUnsub;
    this._progressUnsub=null;this._progressSubPromise=null;
    if(unsub){Promise.resolve(unsub()).catch(()=>{});}
  }
}

class GoveeH1270StudioCardEditor extends HTMLElement {
  constructor(){super();this.attachShadow({mode:"open"});this._config={};this._hass=null;}
  setConfig(c){this._config={...c};this._render();}
  set hass(h){
    this._hass=h;this._render();
    if(h&&!this._deviceRequest&&(!this._devicePollAt||Date.now()-this._devicePollAt>5000)){
      this._devicePollAt=Date.now();
      this._deviceRequest=h1270FetchDevices(h).then(devices=>{this._devices=devices;this._render();}).catch(()=>{}).finally(()=>{this._deviceRequest=null;});
    }
  }
  _render(){if(!this.shadowRoot)return;const lights=h1270Lights(this._hass,this._devices);this.shadowRoot.innerHTML=`<style>.w{display:grid;gap:12px;padding:12px}label{display:grid;gap:5px}input,select{padding:8px;border:1px solid var(--divider-color);border-radius:8px;background:var(--card-background-color);color:var(--primary-text-color)}</style><div class="w"><label>Title<input id="title" value="${h1270Esc(this._config.title||"H1270 Studio")}"></label><label>Default H1270<select id="entity"><option value="">Auto</option>${lights.map(x=>`<option value="${h1270Esc(x.entity_id)}" ${x.entity_id===this._config.entity?"selected":""}>${h1270Esc(x.name)}</option>`).join("")}</select></label><label>Default target<select id="target"><option value="both">Both</option><option value="main" ${this._config.default_target==="main"?"selected":""}>Main</option><option value="background" ${this._config.default_target==="background"?"selected":""}>Background</option></select></label></div>`;this.shadowRoot.querySelectorAll("input,select").forEach(el=>el.addEventListener("change",()=>{const cfg={...this._config,title:this.shadowRoot.querySelector("#title").value,entity:this.shadowRoot.querySelector("#entity").value||undefined,default_target:this.shadowRoot.querySelector("#target").value};this._config=cfg;this.dispatchEvent(new CustomEvent("config-changed",{detail:{config:cfg},bubbles:true,composed:true}));}));}
}

function h1270InstallOrUpgradeElement(name, CurrentClass){
  const Existing=customElements.get(name);
  if(!Existing){customElements.define(name,CurrentClass);return;}
  if(Existing===CurrentClass)return;
  for(const key of Object.getOwnPropertyNames(CurrentClass.prototype)){
    if(key==="constructor")continue;
    const descriptor=Object.getOwnPropertyDescriptor(CurrentClass.prototype,key);
    if(descriptor)Object.defineProperty(Existing.prototype,key,descriptor);
  }
}
function h1270ForceMountedStudioRefresh(){
  const seen=new Set();
  const visit=(root)=>{
    if(!root||seen.has(root)||typeof root.querySelectorAll!=="function")return;
    seen.add(root);
    for(const card of root.querySelectorAll("govee-h1270-studio-card")){
      try{
        card._rendered=false;
        card._renderLanguage=null;
        card._renderCompatibleLights=null;
        card._ensureDevicePolling?.();
        if(typeof card._render==="function")card._render();
      }catch(err){console.warn("H1270 Studio forced refresh failed",err);}
    }
    for(const node of root.querySelectorAll("*")){
      if(node.shadowRoot)visit(node.shadowRoot);
    }
  };
  visit(document);
}
window.__h1270StudioFrontendVersion="14.50";
h1270InstallOrUpgradeElement("govee-h1270-studio-card",GoveeH1270StudioCard);
h1270InstallOrUpgradeElement("govee-h1270-studio-card-editor",GoveeH1270StudioCardEditor);
queueMicrotask(h1270ForceMountedStudioRefresh);
window.customCards=window.customCards||[];
if(!window.customCards.some(c=>c.type==="govee-h1270-studio-card")) window.customCards.push({type:"govee-h1270-studio-card",name:"Govee H1270 Studio",description:"H1270 local Studio: Govee-style draw surface, image/GIF upload, verified Draw Mode, Sync tools, text, presets and AI."});
