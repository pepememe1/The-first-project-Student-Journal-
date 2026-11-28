<script setup>
import { computed, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import { officeApi } from '@/api/endpoints'
import { useLocaleStore } from '@/stores/locale'
import { detectColumns } from '@/utils/officeImport'

const props = defineProps({
  context: { type: String, required: true },
  fields: { type: Array, required: true },
  analyze: { type: Function, required: true },
  apply: { type: Function, required: true },
})
const emit = defineEmits(['close'])
const locale = useLocaleStore()
const tables = ref([])
const sheet = ref(0)
const headerLine = ref(0)
const columns = ref({})
const busy = ref(false)
const reading = ref(false)
const reviewed = ref(false)
const error = ref('')
const result = ref(null)
let generation = 0

const rows = computed(() => tables.value[sheet.value]?.rows || [])
const width = computed(() => rows.value.reduce((max, row) => Math.max(max, row.length), 0))
const header = computed(() => headerLine.value - 1)
const proposals = computed(() => Number.isInteger(headerLine.value) && headerLine.value >= 0
  ? props.analyze(rows.value, header.value, columns.value) : [])
const ready = computed(() => proposals.value.filter(row => !row.issue))

function selectSheet() {
  const found = detectColumns(rows.value, props.fields)
  headerLine.value = found.header + 1
  columns.value = Object.fromEntries(props.fields.map(field => [field, found.columns[field] ?? -1]))
}
watch(sheet, selectSheet)
watch(proposals, () => { reviewed.value = false })
watch(() => props.context, () => {
  generation++
  tables.value = []
  result.value = null
  reviewed.value = false
  reading.value = false
})

async function inspect(event) {
  const file = event.target.files?.[0]
  if (!file) return
  const ticket = ++generation
  tables.value = []
  error.value = ''
  result.value = null
  reviewed.value = false
  reading.value = true
  try {
    const response = await officeApi.tables(file)
    if (ticket !== generation) return
    tables.value = response.data.tables || []
    sheet.value = 0
    selectSheet()
    if (!tables.value.length) error.value = locale.t('office.noTables')
  } catch {
    if (ticket === generation) error.value = locale.t('office.readFailed')
  } finally {
    if (ticket === generation) reading.value = false
  }
}

async function applyRows() {
  if (busy.value || result.value || !reviewed.value || !ready.value.length || ready.value.length > 100) return
  const ticket = generation
  const selected = ready.value
  busy.value = true
  error.value = ''
  try {
    const failed = await props.apply(selected)
    if (ticket === generation) result.value = { written: selected.length - failed.length, failed }
  } catch {
    if (ticket === generation) error.value = locale.t('office.applyFailed')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-dialog class="fixed inset-0 z-[65] grid place-items-center bg-black/45 p-3" @click.self="!busy && emit('close')">
      <section class="max-h-[90dvh] w-full max-w-3xl space-y-3 overflow-auto rounded-lg border border-border2 bg-card p-4">
        <h2 class="text-lg font-semibold">{{ locale.t('office.import') }}</h2>
        <slot />
        <p class="text-sm text-text2">{{ locale.t('office.importHelp') }}</p>
        <input aria-label="XLSX / XLSM / DOCX / CSV / TSV" type="file" accept=".xlsx,.xlsm,.docx,.csv,.tsv"
               :disabled="busy || reading" @change="inspect">
        <p v-if="reading" role="status">{{ locale.t('office.reading') }}</p>
        <p v-if="error" role="alert" class="text-red-600">{{ error }}</p>
        <template v-if="tables.length">
          <label class="block">{{ locale.t('office.sheet') }}
            <select v-model.number="sheet" class="rounded border border-border2 bg-card p-1" :disabled="busy || !!result">
              <option v-for="(table, i) in tables" :key="i" :value="i">{{ table.name }}</option>
            </select>
          </label>
          <label class="block">{{ locale.t('office.header') }}
            <input v-model.number="headerLine" type="number" min="0" :max="rows.length"
                   class="w-20 rounded border border-border2 bg-card p-1" :disabled="busy || !!result">
          </label>
          <div class="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <label v-for="field in fields" :key="field" class="min-w-0 text-sm">
              {{ locale.t(`office.${field}`) }}
              <select v-model.number="columns[field]" class="block w-full rounded border border-border2 bg-card p-1" :disabled="busy || !!result">
                <option :value="-1">—</option>
                <option v-for="column in width" :key="column" :value="column - 1">
                  {{ column }} · {{ rows[header]?.[column - 1] || rows[header + 1]?.[column - 1] || '—' }}
                </option>
              </select>
            </label>
          </div>
          <p class="text-sm">{{ locale.t('office.count', { ready: ready.length, total: proposals.length }) }}</p>
          <p v-if="ready.length > 100" class="text-sm">{{ locale.t('office.batchLimit') }}</p>
          <ol class="max-h-52 overflow-auto border border-border2" :aria-label="locale.t('office.preview')">
            <li v-for="row in proposals" :key="row.source" class="border-b border-border2 px-2 py-1 text-sm">
              {{ row.source }}. {{ row.details }} · {{ locale.t(`office.${row.issue || 'ready'}`) }}
            </li>
          </ol>
          <label v-if="!result" class="flex items-center gap-2 text-sm">
            <input v-model="reviewed" type="checkbox" :disabled="busy" />
            {{ locale.t('office.approve') }}
          </label>
        </template>
        <div v-if="result" role="status">
          {{ locale.t('office.result', { written: result.written, failed: result.failed.length }) }}
          <ul v-if="result.failed.length" class="max-h-32 overflow-auto text-sm">
            <li v-for="row in result.failed" :key="row.source">{{ row.source }}. {{ row.details }}</li>
          </ul>
        </div>
        <footer class="flex justify-end gap-2">
          <AppButton variant="ghost" :disabled="busy" @click="emit('close')">{{ locale.t('common.close', 'Закрыть') }}</AppButton>
          <AppButton v-if="!result" :disabled="busy || !reviewed || !ready.length || ready.length > 100" @click="applyRows">{{ locale.t(busy ? 'office.applying' : 'office.apply') }}</AppButton>
        </footer>
      </section>
    </div>
  </Teleport>
</template>
