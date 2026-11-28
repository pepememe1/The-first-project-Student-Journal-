<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { useLocaleStore } from '@/stores/locale'
import AppButton from '@/components/ui/AppButton.vue'
import StickyXScroll from '@/components/ui/StickyXScroll.vue'

const props = defineProps({
  open: Boolean,
  title: { type: String, default: 'Экспорт документа' },
  requestPreview: { type: Function, required: true },
  requestFile: { type: Function, required: true },
  defaultFormat: { type: String, default: 'xlsx' },
})
const locale = useLocaleStore()
const emit = defineEmits(['close'])
const format = ref(props.defaultFormat)
const compact = ref(false)
const preview = ref(null)
const busy = ref(false)
const error = ref('')
let sequence = 0

function reset() {
  sequence += 1
  format.value = props.defaultFormat
  compact.value = false
  preview.value = null
  error.value = ''
}
async function refresh() {
  preview.value = null
  const id = ++sequence
  busy.value = true
  error.value = ''
  try {
    const result = await props.requestPreview({ fmt: format.value, compact: compact.value, preview: true })
    if (id === sequence) preview.value = result?.data || result
  } catch { if (id === sequence) error.value = locale.t('office.previewFailed') }
  finally { if (id === sequence) busy.value = false }
}
async function download() {
  const id = ++sequence
  busy.value = true
  error.value = ''
  try {
    const result = await props.requestFile({ fmt: format.value, compact: compact.value })
    if (id !== sequence) return
    const blob = result?.blob || result?.data || result
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = result?.filename || `${props.title}.${format.value}`
    a.click()
    URL.revokeObjectURL(url)
  } catch { if (id === sequence) error.value = locale.t('office.downloadFailed') }
  finally { if (id === sequence) busy.value = false }
}
function printPreview() {
  if (!preview.value?.tables?.length) return
  try { window.print() } catch { error.value = locale.t('office.printFailed') }
}

watch(() => props.open, (open) => {
  if (open) { reset(); void refresh() }
  else sequence++
}, { immediate: true })
watch([format, compact], () => { if (props.open) void refresh() })
onBeforeUnmount(() => { sequence++ })
</script>

<template>
  <div v-if="open" v-dialog class="fixed inset-0 z-[70] flex items-center justify-center bg-black/40 p-4" @click.self="emit('close')">
    <div class="flex max-h-[90vh] w-full max-w-4xl flex-col rounded-lg border border-border bg-card p-5 shadow-card">
      <div class="flex items-center justify-between gap-3"><h3 class="font-title text-base font-bold text-text">{{ title }}</h3><button type="button" :aria-label="locale.t('office.close')" class="text-text3" @click="emit('close')">×</button></div>
      <div class="mt-4 flex flex-wrap items-center gap-3 text-sm text-text2">
        <label>{{ locale.t('office.format') }} <select v-model="format" class="rounded border border-border2 bg-card2 px-2 py-1 text-text"><option value="xlsx">Excel (.xlsx)</option><option value="docx">Word (.docx)</option></select></label>
        <label class="inline-flex items-center gap-2"><input v-model="compact" type="checkbox" /> {{ locale.t('office.compact') }}</label>
        <AppButton variant="ghost" size="sm" :disabled="busy" @click="refresh">{{ locale.t('office.refresh') }}</AppButton>
      </div>
      <p v-if="error" class="mt-3 text-sm text-red-500" role="alert">{{ error }}</p>
      <StickyXScroll class="mt-4 min-h-0 flex-1 overflow-y-auto rounded border border-border2 p-3">
        <p v-if="busy" class="text-sm text-text3">{{ locale.t('office.building') }}</p>
        <template v-else-if="preview?.tables?.length">
          <section v-for="(table, index) in preview.tables" :key="index" class="mb-4 last:mb-0"><h4 class="mb-2 font-semibold text-text">{{ table.name }}</h4><p v-if="table.text" class="whitespace-pre-wrap">{{ table.text }}</p><table v-else class="w-full border-collapse" :class="compact ? 'text-xs' : 'text-sm'"><tr v-for="(row, i) in table.rows" :key="i"><td v-for="(cell, j) in row" :key="j" class="border border-border2 px-2 py-1 text-text2">{{ cell }}</td></tr></table></section>
        </template>
        <p v-else class="text-sm text-text3">{{ locale.t('office.previewEmpty') }}</p>
      </StickyXScroll>
      <div class="mt-4 flex flex-wrap justify-end gap-2"><AppButton variant="ghost" @click="emit('close')">{{ locale.t('office.close') }}</AppButton><AppButton variant="ghost" :disabled="busy || !preview" @click="printPreview">{{ locale.t('office.print') }}</AppButton><AppButton variant="green" :disabled="busy" @click="download">{{ locale.t('office.download') }}</AppButton></div>
    </div>
  </div>
  <Teleport to="body">
    <article v-if="open && preview?.tables?.length" class="office-print-sheet" :class="{ 'is-compact': compact }">
      <h1>{{ title }}</h1>
      <section v-for="(table, index) in preview.tables" :key="index">
        <h2 v-if="table.name && preview.tables.length > 1">{{ table.name }}</h2>
        <p v-if="table.text">{{ table.text }}</p>
        <table v-else>
          <tbody>
            <tr v-for="(row, i) in table.rows" :key="i">
              <td v-for="(cell, j) in row" :key="j">{{ cell }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </article>
  </Teleport>
</template>

<style>
.office-print-sheet { display: none; }
@media print {
  @page officeSheet { size: A4 landscape; margin: 10mm; }
  body:has(> .office-print-sheet) > :not(.office-print-sheet) { display: none !important; }
  body > .office-print-sheet { display: block; page: officeSheet; color: #000; background: #fff; font: 12pt "Times New Roman", serif; }
  .office-print-sheet.is-compact { font-size: 9pt; }
  .office-print-sheet h1 { margin-bottom: 5mm; font-size: 16pt; }
  .office-print-sheet table { border-collapse: collapse; width: 100%; margin-bottom: 5mm; }
  .office-print-sheet tr { break-inside: avoid; }
  .office-print-sheet td { border: 1px solid #555; padding: 2mm; white-space: pre-wrap; overflow-wrap: anywhere; }
}
</style>
