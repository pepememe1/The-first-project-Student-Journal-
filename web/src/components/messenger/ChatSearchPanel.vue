<script setup>
// ChatSearchPanel — поиск по переписке открытой беседы: строка запроса и результаты под
// шапкой чата. Открывает его панель беседы (ConversationInfo → @search), поэтому «открыто
// ли» держит ChatThread, а сам запрос живёт здесь и гаснет вместе с панелью. Сообщение,
// которого уже нет в подгруженной ленте, видно текстом прямо в результатах.
import { ref, onBeforeUnmount } from 'vue'
import { storeToRefs } from 'pinia'
import { Search, X } from '@lucide/vue'
import { useMessengerStore } from '@/stores/messenger'
import { useLocaleStore } from '@/stores/locale'

//Время — тем же форматом, что в ленте: его передаёт ChatThread, второй копии нет.
defineProps({ formatTime: { type: Function, required: true } })
const emit = defineEmits(['close', 'jump'])
const m = useMessengerStore()
const locale = useLocaleStore()
const { searchResults, searching, searchExpanded } = storeToRefs(m)

const query = ref('')
let timer = null
function onInput() {
  clearTimeout(timer)
  timer = setTimeout(() => m.searchInActive(query.value), 300)
}
//Отложенный запрос не должен вернуть результаты в уже закрытый поиск.
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <div v-back-close="() => emit('close')" class="shrink-0 border-b border-border bg-card">
    <div class="flex items-center gap-2 px-3 py-2">
      <Search class="size-4 shrink-0 text-text3" />
      <input v-model="query" @input="onInput" autofocus :placeholder="locale.t('chatThread.searchByMeaning', 'Поиск по смыслу…')"
             class="h-8 min-w-0 flex-1 bg-transparent text-sm text-text outline-none" />
      <button type="button" @click="emit('close')" :aria-label="locale.t('chatThread.closeSearch', 'Закрыть поиск')"
              class="grid size-7 shrink-0 place-items-center rounded-md text-text3 hover:bg-bg2"><X class="size-4" /></button>
    </div>
    <!-- Показываем, чем модель дополнила запрос: иначе непонятно, почему нашлось
         сообщение, в котором искомого слова нет. -->
    <p v-if="searchExpanded.length && query.trim()"
       class="border-t border-border px-3 py-1.5 text-[11px] text-text3">
      {{ locale.t('chatThread.alsoSearching', { terms: searchExpanded.join(', ') }) }}
    </p>
    <div v-if="query.trim()" class="max-h-56 overflow-y-auto border-t border-border">
      <p v-if="searching" class="p-3 text-center text-xs text-text3">{{ locale.t('chatThread.searching', 'Ищем…') }}</p>
      <p v-else-if="!searchResults?.length" class="p-3 text-center text-xs text-text3">{{ locale.t('chatThread.nothingFound', 'Ничего не найдено.') }}</p>
      <button v-for="r in searchResults" :key="r.id" type="button" @click="emit('jump', r)"
              class="flex w-full flex-col items-start gap-0.5 border-b border-border/50 px-3 py-2 text-left hover:bg-bg2">
        <span class="text-[11px] font-semibold text-accent">{{ r.sender_name || (r.mine ? locale.t('chatThread.you', 'Вы') : '') }} · {{ formatTime(r.created_at) }}</span>
        <span class="line-clamp-2 text-sm text-text">{{ r.body }}</span>
      </button>
    </div>
  </div>
</template>
