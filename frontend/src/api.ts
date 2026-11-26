import type { Devices, MyVoice, SessionDetail, SessionSummary, Settings, Sources, Status, Vocab, Voice } from './types'

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!r.ok) {
    let detail = r.statusText || `Request failed (${r.status})`
    try {
      const data = await r.json()
      if (typeof data.detail === 'string') detail = data.detail
    } catch {
      /* not JSON */
    }
    throw new Error(detail)
  }
  return r.json() as Promise<T>
}

const enc = encodeURIComponent

export interface ImportOptions {
  language?: string
  translate?: boolean
  backend?: string
  vocab_sets?: string[]
  mic_speakers?: number | 'auto'
}

/** Upload a recording (the body is the file itself); XHR rather than fetch, for upload progress. */
function upload(file: File, opts: ImportOptions, onProgress?: (fraction: number) => void): Promise<SessionSummary> {
  const q = new URLSearchParams({ filename: file.name, recorded: String(file.lastModified || 0) })
  if (opts.language) q.set('language', opts.language)
  if (opts.translate !== undefined) q.set('translate', String(opts.translate))
  if (opts.backend) q.set('backend', opts.backend)
  if (opts.vocab_sets) q.set('vocab_sets', opts.vocab_sets.join(','))
  if (opts.mic_speakers !== undefined) q.set('mic_speakers', String(opts.mic_speakers))
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest()
    x.open('POST', `/sessions/import?${q}`)
    x.setRequestHeader('Content-Type', 'application/octet-stream')
    x.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total)
    x.onload = () => {
      let data: { detail?: unknown } | null = null
      try {
        data = JSON.parse(x.responseText)
      } catch {
        /* not JSON */
      }
      if (x.status >= 200 && x.status < 300 && data) resolve(data as SessionSummary)
      else reject(new Error(typeof data?.detail === 'string' ? data.detail : x.statusText || `Upload failed (${x.status})`))
    }
    x.onerror = () => reject(new Error('The upload failed. Is Aku still running?'))
    x.send(file)
  })
}
type Track = 'system' | 'mic'

export const api = {
  status: () => req<Status>('GET', '/status'),
  devices: () => req<Devices>('GET', '/devices'),
  sessions: () => req<SessionSummary[]>('GET', '/sessions'),
  session: (id: string) => req<SessionDetail>('GET', `/sessions/${enc(id)}`),
  start: (body: Partial<Sources> & { backend?: string; vocab_sets?: string[]; language?: string; translate?: boolean; interview?: boolean; mic_speakers?: number | 'auto' }) =>
    req<SessionSummary>('POST', '/sessions', body),
  importRecording: upload,
  stop: (id: string, speakers: number | 'auto', mic_speakers: number | 'auto' = 'auto') =>
    req<SessionSummary>('POST', `/sessions/${enc(id)}/stop`, { speakers, mic_speakers }),
  pause: (id: string) => req<Status>('POST', `/sessions/${enc(id)}/pause`),
  resume: (id: string) => req<Status>('POST', `/sessions/${enc(id)}/resume`),
  liveSpeakers: (id: string, speakers: number | 'auto', track: Track = 'system') =>
    req<Status>('POST', `/sessions/${enc(id)}/live-speakers`, { speakers, track }),
  diarize: (id: string, speakers: number | 'auto', track: Track = 'system') =>
    req<SessionSummary>('POST', `/sessions/${enc(id)}/diarize`, { speakers, track }),
  setSpeaker: (id: string, spk: string, body: { name?: string; remember_voice?: boolean; me?: boolean }) =>
    req<SessionDetail>('PUT', `/sessions/${enc(id)}/speakers/${enc(spk)}`, body),
  finalize: (id: string, title: string, output_folder: string) =>
    req<SessionDetail>('POST', `/sessions/${enc(id)}/finalize`, { title, output_folder: output_folder || null }),
  improve: (id: string, engine: 'local_large' | 'cloud' | 'cloud_diarize') =>
    req<SessionSummary>('POST', `/sessions/${enc(id)}/improve`, { engine }),
  recover: (id: string) => req<SessionSummary>('POST', `/sessions/${enc(id)}/recover`),
  deleteAudio: (id: string) => req<SessionSummary>('DELETE', `/sessions/${enc(id)}/audio`),
  deleteSession: (id: string) => req<{ deleted: string }>('DELETE', `/sessions/${enc(id)}`),
  settings: () => req<Settings>('GET', '/settings'),
  saveSettings: (body: Record<string, unknown>) => req<Settings>('PUT', '/settings', body),
  configureShortcut: () => req<Settings['shortcut']>('POST', '/shortcut/configure'),
  vocab: () => req<Vocab>('GET', '/vocab'),
  saveVocab: (body: Vocab) => req<Vocab>('PUT', '/vocab', body),
  addRule: (wrong: string, right: string, session?: string, set?: string) =>
    req<Vocab>('POST', '/vocab/replace-rule', { wrong, right, session, set }),
  voices: () => req<Voice[]>('GET', '/voiceprints'),
  enrolMyVoice: (seconds: number) => req<MyVoice[]>('POST', '/voiceprints/me', { seconds }),
  forgetMyVoice: () => req<{ forgotten: number }>('DELETE', '/voiceprints/me'),
  forgetVoice: (name: string) => req<{ forgotten: number }>('DELETE', `/voiceprints/${enc(name)}`),
  clipUrl: (id: string, spk: string) => `/sessions/${enc(id)}/speakers/${enc(spk)}/clip?t=${Date.now()}`,
  audioUrl: (id: string, start: number, end: number) =>
    `/sessions/${enc(id)}/audio?start=${start.toFixed(2)}&end=${end.toFixed(2)}&track=mix`,
}
