<!-- 全局配置 -->
<template>
  <n-config-provider
    :locale="naiveLocale"
    :date-locale="naiveDateLocale"
    :theme="theme"
    :theme-overrides="themeOverrides"
    abstract
    inline-theme-disabled
    preflight-style-disabled
  >
    <n-global-style />
    <n-loading-bar-provider>
      <n-dialog-provider>
        <n-notification-provider>
          <n-message-provider :max="1" placement="bottom">
            <n-modal-provider>
              <slot />
              <NaiveProviderContent />
            </n-modal-provider>
          </n-message-provider>
        </n-notification-provider>
      </n-dialog-provider>
    </n-loading-bar-provider>
  </n-config-provider>
</template>

<script setup lang="ts">
import {
  zhCN,
  dateZhCN,
  itIT,
  dateItIT,
  heIL,
  dateHeIL,
  ruRU,
  dateRuRU,
  jaJP,
  dateJaJP,
  enUS,
  dateEnUS,
  darkTheme,
  useOsTheme,
  useLoadingBar,
  useModal,
  useDialog,
  useMessage,
  useNotification,
  GlobalThemeOverrides,
} from "naive-ui";
import { useI18n } from "vue-i18n";
import { useSettingStore } from "@/stores/setting";
import { getCurrentWindow } from "@tauri-apps/api/window";

// 设置
const settingStore = useSettingStore();
const { locale } = useI18n();

const naiveLocale = computed(() => {
  if (locale.value.startsWith("zh")) return zhCN;
  if (locale.value.startsWith("it")) return itIT;
  if (locale.value === "he-IL") return heIL;
  if (locale.value === "ru-RU") return ruRU;
  if (locale.value === "ja-JP") return jaJP;
  return enUS;
});
const naiveDateLocale = computed(() => {
  if (locale.value.startsWith("zh")) return dateZhCN;
  if (locale.value.startsWith("it")) return dateItIT;
  if (locale.value === "he-IL") return dateHeIL;
  if (locale.value === "ru-RU") return dateRuRU;
  if (locale.value === "ja-JP") return dateJaJP;
  return dateEnUS;
});

// 操作系统主题
const osTheme = useOsTheme();

// 全局主题
const themeOverrides = shallowRef<GlobalThemeOverrides>({
  common: {
    borderRadius: "8px",
  },
});

// 获取明暗模式
const theme = computed(() => {
  return settingStore.themeMode === "auto"
    ? // 跟随系统
      osTheme.value === "dark"
      ? darkTheme
      : null
    : // 自定义
      settingStore.themeMode === "dark"
      ? darkTheme
      : null;
});

// 同步原生标题栏主题
const syncNativeTheme = async (): Promise<void> => {
  try {
    await getCurrentWindow().setTheme(
      settingStore.themeMode === "auto" ? null : settingStore.themeMode,
    );
  } catch (error) {
    console.warn("[YDL GUI] failed to sync native window theme:", error);
  }
};

watch(
  () => settingStore.themeMode,
  () => void syncNativeTheme(),
  { immediate: true },
);

// 挂载工具
const NaiveProviderContent = defineComponent({
  setup() {
    // 进度条
    window.$loadingBar = useLoadingBar();
    // 通知
    window.$notification = useNotification();
    // 信息
    window.$message = useMessage();
    // 对话框
    window.$dialog = useDialog();
    // 模态框
    window.$modal = useModal();
  },
  render() {
    return h("div", { className: "main-tools" });
  },
});
</script>
