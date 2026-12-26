import { defineStore } from "pinia";
import { isValidUrl } from "@/utils/validate";

export const BATCH_LIMIT = 50;

/** 从批量输入文本提取去重后的有效网址 */
export const extractUrls = (sourceText: string): string[] =>
  Array.from(
    new Set(
      sourceText
        .split(/\s+/)
        .map((item) => item.trim())
        .filter(isValidUrl),
    ),
  );

/** 本次应用会话的归档待处理链接，批量输入和剩余链接独立保存，切页不丢失。 */
export const useArchiveBatchStore = defineStore("archiveBatch", () => {
  const batchInput = ref("");
  const batchParsing = ref(false);
  const batchUrls = computed(() => extractUrls(batchInput.value));
  const sessionId = ref<string | null>(null);
  const pendingUrls = shallowReactive(new Set<string>());
  const seen = new Set<string>();
  const remaining = computed(() => pendingUrls.size);
  const stageCount = computed(() =>
    Math.min(remaining.value, Math.max(0, BATCH_LIMIT - batchUrls.value.length)),
  );

  /** 合并归档选中的链接，保持顺序，并在当前批次会话内去重 */
  const enqueue = (selected: string[]): string => {
    if (!remaining.value || !sessionId.value) {
      sessionId.value = `archive_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      seen.clear();
    }

    const existing = new Set(batchUrls.value);
    for (const url of selected) {
      if (!isValidUrl(url) || seen.has(url)) continue;
      seen.add(url);
      if (!existing.has(url)) pendingUrls.add(url);
    }
    return sessionId.value;
  };

  /** 填充当前输入的空余容量，不修改已有链接，也不启动解析 */
  const stageNext = (): void => {
    const capacity = stageCount.value;
    if (batchParsing.value || !capacity) return;

    const existing = new Set(batchUrls.value);
    const staged: string[] = [];
    for (const url of pendingUrls) {
      if (staged.length >= capacity) break;
      pendingUrls.delete(url);
      if (existing.has(url)) continue;
      staged.push(url);
    }
    if (!pendingUrls.size) seen.clear();
    if (staged.length) {
      batchInput.value +=
        (batchInput.value && !/\s$/.test(batchInput.value) ? "\n" : "") + staged.join("\n");
    }
  };

  /** 已由手工或外部导入提交的同一链接不再重复加入待处理批次 */
  const removeSubmitted = (submitted: Iterable<string>): void => {
    for (const url of submitted) pendingUrls.delete(url);
    if (!pendingUrls.size) seen.clear();
  };

  /** 仅清空尚未加入输入框的链接，不删除已提交或手工输入的内容 */
  const discard = (): void => {
    sessionId.value = null;
    pendingUrls.clear();
    seen.clear();
  };

  return {
    batchInput,
    batchParsing,
    batchUrls,
    sessionId,
    pendingUrls,
    remaining,
    stageCount,
    enqueue,
    stageNext,
    removeSubmitted,
    discard,
  };
});
