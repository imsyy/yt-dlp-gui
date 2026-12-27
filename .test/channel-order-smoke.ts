import { createApp, h } from "vue";
import { createPinia } from "pinia";
import piniaPluginPersistedstate from "pinia-plugin-persistedstate";
import { createRouter, createMemoryHistory, RouterView } from "vue-router";
import { mockIPC, mockWindows } from "@tauri-apps/api/mocks";
import { emit } from "@tauri-apps/api/event";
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
let ids = JSON.parse(sessionStorage.getItem("smokeChannels") || '["b","a","c"]') as string[];
const calls: string[] = [];
mockWindows("main");
mockIPC((cmd) => {
  calls.push(cmd);
  if (cmd === "channel_list") return ids.map(channel);
  if (cmd === "channel_get_videos") return {items: [], total: 0, page: 1, pageSize: 1000};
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
  getOrder: () => settings.channelArchiveOrder,
  getCalls: () => [...calls],
  async setChannels(next: string[]) {
    ids = next;
    sessionStorage.setItem("smokeChannels", JSON.stringify(next));
    await emit("channel-sync-progress", {channelId: next[0],status:"completed",totalSynced:0,newSynced:0});
  }
});
router.push({name:"toolbox-channel"}).then(() => app.mount("#app"));
