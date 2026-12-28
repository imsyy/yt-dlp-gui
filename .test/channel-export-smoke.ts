import { createApp, h } from "vue";
import { createPinia } from "pinia";
import piniaPluginPersistedstate from "pinia-plugin-persistedstate";
import { createRouter, createMemoryHistory, RouterView } from "vue-router";
import { mockIPC, mockWindows } from "@tauri-apps/api/mocks";
import ChannelArchive from "@/pages/toolbox/ChannelArchive.vue";
import Provider from "@/components/Provider.vue";
import i18n, { setI18nLocale } from "@/locales";
import { useSettingStore } from "@/stores/setting";
import "@/styles/main.scss";

const channel = (id: string) => ({
  id, url: "https://example.com/" + id, title: "Channel " + id.toUpperCase(),
  uploader: "", uploaderId: "", avatar: "", banner: "", description: "",
  platform: "youtube", subscriberCount: 1, videoCount: 0,
  lastSyncedAt: null, syncStatus: "idle", syncError: null, createdAt: 0
});
const ids = ["a", "b"];
const row = (id: string) => ({
  id: id+"-video", channelId: id, videoId: id+"-video", title: "Video "+id.toUpperCase(),
  url: "https://example.invalid/"+id, thumbnail: "", duration: 60, viewCount: 1,
  publishedAt: null, publishedAccuracy: "approx", contentType: "video", createdAt: 0,
  manuallyDownloaded: false
});
const result = (id: string) => ({items:[row(id)], total:1, page:1, pageSize:1000});
let pendingB: ((value: unknown)=>void) | undefined;
let pendingSave: ((value: string|null)=>void) | undefined;
const saves: unknown[] = [], writes: unknown[] = [];
mockWindows("main");
mockIPC((cmd, args) => {
  if (cmd === "channel_list") return ids.map(channel);
  if (cmd === "channel_get_videos") {
    const id = (args as any).query.channelId;
    if(id === "b") return new Promise(resolve => { pendingB=resolve; });
    return result(id);
  }
  if (cmd === "plugin:dialog|save") {
    saves.push((args as any).options);
    return new Promise<string|null>(resolve => { pendingSave=resolve; });
  }
  if (cmd === "tool_save_text_to_file") { writes.push(args); return null; }
  if (cmd === "channel_enrich_active" || cmd === "db_get_history") return [];
  return null;
},{shouldMockEvents: true});
const pinia = createPinia();
pinia.use(piniaPluginPersistedstate);
const router = createRouter({ history: createMemoryHistory(), routes: [
  { path: "/", name: "toolbox-channel", component: ChannelArchive },
  { path: "/tools", name: "toolbox", component: { render: () => h("div", "Tools") }},
] });
const app = createApp({render: () => h(Provider, null, {default: () =>
    h("div", {style:"height:100%;padding:16px"},[h(RouterView)])
})});
app.use(i18n); app.use(pinia); app.use(router);
setI18nLocale("en-US");
const settings = useSettingStore(pinia);
settings.locale = "en-US";settings.themeMode = "dark";
Object.assign(window, {
  getSaves: () => saves,
  getWrites: () => writes,
  waitingB: () => !!pendingB,
  finishB: () => { pendingB?.(result("b")); pendingB=undefined; },
  finishSave: (value: string|null) => { pendingSave?.(value); pendingSave=undefined; }
});
router.push({name:"toolbox-channel"}).then(() => app.mount("#app"));
