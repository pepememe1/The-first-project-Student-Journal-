// mediaSrc.test.mjs — гифки Klipy с нашего сервера, и только настоящими адресами.
//
// 12.11.2026, жалоба Влада: гиф-аватарки и баннеры показывали «CONTENT NO LONGER
// AVAILABLE», гифки грузились не до конца. Причина — с 23.10 мы подставляли `.webp` и `.mp4`
// вместо `.gif` в тот же путь, считая, что Klipy держит рядом кадр и ролик. У Klipy это
// файлы с другими именами: на `.mp4` CDN отвечал 404, а на `.webp` — заглушкой с кодом 200.
// Держится:
//   • гифка Klipy идёт с нашего сервера (телефон, сайт) или через кэш программы;
//   • ни один файл клиента не строит адрес «другого вида» той же гифки сменой расширения;
//   • аватарка, баннер и гифка в ленте проявляются, когда загружены целиком.
//
// ⚠️ ОБРАТНЫЙ ХОД ПРОВЕРЕН: вернуть в Avatar.vue `.replace(/\.gif$/i, '.webp')` — краснеет
// второй тест; убрать `@load="loaded = true"` у аватарки — краснеет третий.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { readSource } from './_readSource.mjs'

//api/server.js читает адрес сервера из localStorage при загрузке модуля.
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
const { klipyMirror, mediaSrc } = await import('../src/utils/mediaSrc.js')
const { getApiBase } = await import('../src/api/server.js')

const GIF = 'https://static.klipy.com/ii/8ce8357c78ea940b9c2015daf05ce1a5/77/54/Bdsl9Upy.gif'
//Та же гифка с нашего сервера (27.10.2026): без VPN CDN Klipy открывается не у всех.
const MIRROR = '/media/klipy/ii/8ce8357c78ea940b9c2015daf05ce1a5/77/54/Bdsl9Upy.gif?v=2'

test('гифка идёт с нашего сервера, в программе — через её кэш', () => {
  //Приложение Android открыто с https://localhost — тоже петля. До 23.10.2026 гифки там
  //уходили на /desk/media, которого в телефоне нет, и не показывались вовсе.
  //Обратный ход: убрать проверку Capacitor из isPcProgram — краснеет.
  assert.equal(mediaSrc(GIF), MIRROR, 'сайт')
  const saved = globalThis.window
  try {
    globalThis.window = { location: { hostname: 'localhost', port: '' },
      Capacitor: { isNativePlatform: () => true } }
    const base = getApiBase()
    assert.ok(base.startsWith('https://'), 'в приложении адрес сервера обязан быть известен')
    assert.equal(mediaSrc(GIF), base + MIRROR, 'телефон')
    globalThis.window = { location: { hostname: '127.0.0.1', port: '51234' } }
    assert.equal(mediaSrc(GIF), '/desk/media?u=' + encodeURIComponent(GIF), 'программа: через свой кэш')
  } finally {
    globalThis.window = saved
  }
  assert.equal(klipyMirror(GIF + '?x=1'), '', 'запрос в адресе сервер отбрасывает')
  assert.equal(klipyMirror('https://static.klipy.com/ii/x%20y.gif'), '')
  assert.equal(klipyMirror('https://static.klipy.com/ii/x.svg'), '', 'только картинки и ролики')
  assert.equal(klipyMirror('https://evil.example/ii/x.gif'), '')
})

function* sourceFiles(dir) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) yield* sourceFiles(full)
    else if (/\.(vue|js)$/.test(name)) yield full
  }
}

test('🔒 никто не выдумывает адрес кадра или ролика гифки сменой расширения', () => {
  //Свойство по всему web/src, а не перечень компонентов: следующий, кто захочет
  //«облегчить» гифку, напишет замену в новом месте.
  const SWAP = /\.gif\$\/i?\s*,\s*['"`]\.(webp|mp4|jpe?g|png)['"`]/
  const root = fileURLToPath(new URL('../src', import.meta.url))
  const offenders = []
  let scanned = 0
  for (const file of sourceFiles(root)) {
    scanned += 1
    if (SWAP.test(readFileSync(file, 'utf8'))) offenders.push(file)
  }
  assert.ok(scanned > 50, 'обход ослеп — файлов не нашлось')
  assert.deepEqual(offenders, [],
    'у Klipy кадр и ролик — файлы с другими именами: по подменённому адресу CDN отдаёт заглушку')
})

test('аватарка, баннер и гифка в ленте проявляются, когда загружены целиком', () => {
  const avatar = readSource('components/ui/Avatar.vue')
  assert.match(avatar, /@load="loaded = true"/, 'аватарка не узнаёт, что гифка догрузилась')
  assert.match(avatar, /:class="imageOk \? '' : 'opacity-0'"/, 'недокачанная гифка снова видна по строкам')
  assert.match(avatar, /<RoleAvatarIcon v-if="hasRoleIcon && !imageOk"/,
    'пока гифка грузится, на месте аватарки должен быть значок, а не пустота')
  const card = readSource('components/messenger/PeerProfileCard.vue')
  assert.match(card, /@load="bannerLoaded = true"/)
  assert.match(card, /bannerShown \? '' : 'opacity-0'/)
  const inFeed = readSource('components/messenger/GifImage.vue')
  assert.match(inFeed, /@load="state = 'ok'"/)
  assert.match(inFeed, /\.gb-gif--loading \.gb-gif__img[\s\S]{0,200}?opacity: 0/)
})

test('новый адрес гифки начинает загрузку без ошибки старой картинки', () => {
  const inFeed = readSource('components/messenger/GifImage.vue')
  assert.match(inFeed, /watch\(imageSrc,\s*\(\)\s*=>\s*\{\s*state\.value = 'loading'/)
  assert.match(inFeed, /<img\s+:key="imageSrc"\s+:src="imageSrc"/,
    'при смене адреса новый элемент не принимает события прежней картинки')
})
