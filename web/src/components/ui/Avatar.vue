<script setup>
// Avatar — круглая аватарка: показывает картинку (prefs.avatar) либо, если её нет,
// значок РОЛИ (RoleAvatarIcon, Discord-style — «у каждой роли свой значок») цветом
// профиля человека; для ролей вне списка (роль неизвестна/не передана — маскот,
// групповой чат и т.п.) — инициалы по ФИО, как было. Единый вид во всех местах
// (список чатов, карточка, каталог людей, модерация).
import { computed, ref, watch } from 'vue'
import { useLocaleStore } from '@/stores/locale'
import RoleAvatarIcon from '@/components/ui/RoleAvatarIcon.vue'
import { isKlipyUrl, mediaSrc } from '@/utils/mediaSrc'
const locale = useLocaleStore()

const props = defineProps({
  src: { type: String, default: '' },
  name: { type: String, default: '' },
  size: { type: Number, default: 40 },
  online: { type: Boolean, default: false },
  //Какую часть картинки оставлять при кадрировании в круг. Аватарки людей обрезаны по
  //центру ещё при загрузке, а спрайт маскота — фигура в полный рост: без 'top' в кружок
  //попало бы туловище вместо морды.
  position: { type: String, default: 'center' },
  //Роль (student/teacher/admin/parent/moderation) — выбирает значок по умолчанию.
  //Пусто/неизвестная роль — откат на инициалы (прежнее поведение, для маскота/групп/
  //каналов и т.п.). 'moderation' — не роль аккаунта, а синтетический peer чата с
  //администрацией (см. RoleAvatarIcon.vue).
  role: { type: String, default: '' },
  //Цвет фона значка роли — обычно profilePlate(prefs.profile_color) вызывающей стороны.
  //На инициалы НЕ влияет (у них свой класс bg-accent, как было всегда).
  color: { type: String, default: '' },
})

const ROLE_ICONS = new Set(['admin', 'teacher', 'student', 'parent', 'moderation'])
const hasRoleIcon = computed(() => ROLE_ICONS.has(props.role))

//Картинка через `mediaSrc`: ссылка боя на аватарку открывается от адреса сервера, а
//внутри программы гифка идёт через кэш (см. utils/mediaSrc.js).
const shown = computed(() => mediaSrc(props.src))
//Не загрузилась (сменили аватарку, а список ещё не перечитан; нет сети) — рисуем значок
//роли или инициалы, а не пустой кружок. Новая ссылка — новая попытка.
const failed = ref(false)
//Гифка Klipy весит сотни килобайт, и браузер рисует её по строкам сверху вниз: недокачанная
//аватарка выглядела обрезанной (жалоба Влада 12.11.2026). Поэтому гифка проявляется, когда
//загружена целиком, а до тех пор виден значок роли или инициалы. Обычная картинка — сразу.
const gif = computed(() => isKlipyUrl(props.src))
const loaded = ref(false)
const imageOk = computed(() => !!shown.value && !failed.value && (loaded.value || !gif.value))
watch(shown, () => { failed.value = false; loaded.value = false })

const initials = computed(() => {
  const p = (props.name || '').trim().split(/\s+/)
  return ((p[0]?.[0] || '') + (p[1]?.[0] || '')).toUpperCase() || '?'
})
</script>

<template>
  <div class="relative shrink-0" :style="{ width: size + 'px', height: size + 'px' }">
    <div class="relative size-full overflow-hidden rounded-full" :class="hasRoleIcon || imageOk ? '' : 'bg-accent'">
      <RoleAvatarIcon v-if="hasRoleIcon && !imageOk" :role="role" :color="color || undefined" />
      <span v-else-if="!imageOk" class="grid size-full place-items-center font-bold text-white"
            :style="{ fontSize: Math.round(size * 0.4) + 'px' }">{{ initials }}</span>
      <img v-if="shown && !failed" :src="shown" alt="" decoding="async"
           class="absolute inset-0 size-full object-cover" :class="imageOk ? '' : 'opacity-0'"
           :style="{ objectPosition: position }" @load="loaded = true" @error="failed = true" />
    </div>
    <span v-if="online" :title="locale.t('profilePanel.online', 'в сети')"
          class="absolute bottom-0 right-0 size-3 rounded-full border-2 border-card" style="background:#2e9e5b"></span>
  </div>
</template>
