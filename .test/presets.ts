import { createApp, h } from "vue";
import { createPinia } from "pinia";
import piniaPluginPersistedstate from "pinia-plugin-persistedstate";
import { createRouter, createMemoryHistory, RouterView } from "vue-router";
import { mockIPC, mockWindows } from "@tauri-apps/api/mocks";
import Home from "@/pages/Home.vue";
import Provider from "@/components/Provider.vue";
import i18n, { setI18nLocale } from "@/locales";
import { useSettingStore } from "@/stores/setting";
import { useDownloadStore } from "@/stores/download";
import "@/styles/main.scss";
mockWindows("main");
const calls: {cmd:string,args:unknown}[] = [];
mockIPC((cmd,args) => {
  calls.push({cmd,args});
  if (cmd === "plugin:dialog|open") return "/recipe-folder";
  if (cmd === "db_get_tasks" || cmd === "db_get_history") return [];
  if (cmd === "fetch_video_info") { const formats=[{format_id:"360",height:360,width:640,vcodec:"h264",acodec:"aac",ext:"mp4"},{format_id:"480",height:480,width:854,vcodec:"h264",acodec:"aac",ext:"mp4"},{format_id:"2160",height:2160,width:3840,vcodec:"av1",acodec:"aac",ext:"mp4"}]; const url = String((args as {url:string}).url); const sparse = [{format_id:"silent",height:480,width:854,fps:30,vcodec:"h264",acodec:"none",ext:"mp4",vbr:900,filesize:900},{format_id:"muxed",height:480,width:854,fps:30,vcodec:"h264",acodec:"aac",ext:"mp4",tbr:1050,filesize:1050},{format_id:"original-opus",vcodec:"none",acodec:"opus",ext:"webm",abr:128,format_note:"original"}]; return {info:{title:"Synthetic fixture",thumbnail:"",duration:50,formats:url.endsWith("/too-high") ? formats.slice(-1) : url.includes("/sparse") ? sparse : formats,subtitles:{},automatic_captions:{}},playlistIncomplete:false}; }
  if (cmd === "get_ffmpeg_status") return {installed:true,runnable:true};
  return null;
},{shouldMockEvents:true});
const pinia = createPinia(); pinia.use(piniaPluginPersistedstate);
const router = createRouter({history:createMemoryHistory(),routes:[
  {path:"/",name:"home",component:Home},
  {path:"/pending",name:"pending",component:{render:()=>h("div","Pending")}},
  {path:"/downloads",name:"downloads",component:{render:()=>h("div","Downloads")}},
]});
const app = createApp({render:()=>h(Provider,null,{default:()=>h("div",{style:"height:100vh"},[h(RouterView)])})});
app.use(i18n);app.use(pinia);app.use(router);
setI18nLocale("ja-JP");
const settings=useSettingStore(pinia);
const downloads=useDownloadStore(pinia);
settings.locale="ja-JP";settings.preferredVideoCodec="h264";settings.themeMode="dark";settings.homeDownloadBehavior="quick";settings.showHomeTips=false;settings.downloadDir="/default-folder";settings.maxConcurrentDownloads=10;
Object.assign(window,{switchLocale:(locale: "en-US" | "ja-JP")=>{settings.locale=locale;setI18nLocale(locale)},getSettings:()=>({id:settings.quickPresetId,presets:settings.quickPresets,defaultDir:settings.downloadDir,defaultMode:settings.quickDownloadMode,defaultTemplate:settings.outputTemplate}),getCalls:()=>calls, goHome:()=>router.push({name:"home"}), retryFirst:async()=>{
const task=downloads.tasks.find(t=>t.url.endsWith("/video1"));
if (!task || !settings.activeQuickPreset) throw new Error("missing task or preset");
const id=task.id; await downloads.cancelTask(id);
settings.activeQuickPreset.options.quickMaxHeight=2160;
settings.activeQuickPreset.options.downloadDir="/changed";
return downloads.retryTask(id);
}});
router.push({name:"home"}).then(()=>app.mount("#app"));
