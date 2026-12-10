import { useEffect, useState } from 'react'
import { listInstalledModels } from '@/lib/localOllama'
import styles from '@/pages/LocalPage.module.css'

type GuideRow = {
  name: string
  pull: string
  note: number
  figures: number
  speed: number
  memory: number
  use: string
  onMac: (names: string[]) => boolean
}

function has(names: string[], needle: string): boolean {
  return names.some((name) => name.toLowerCase().includes(needle))
}

/** Desk guide for a local equity note, not a live bake-off.
 *  Public local checks through 10 Dec 2026, plus how these models have read here.
 *  Note = rating and 12-month target in this desk's format.
 *  Figures = stays with the packet. Speed and memory are for a Mac-class machine.
 */
const ROWS: GuideRow[] = [
  {
    name: 'GPT-oss 20B finance',
    pull: 'already installed',
    onMac: (names) => names.some((name) => {
      const model = name.toLowerCase()
      return model.includes('gpt-oss') && !model.includes('120')
    }),
    note: 9,
    figures: 8,
    speed: 8,
    memory: 8,
    use: 'The batch model. The finance fine-tune writes the note this desk expects.',
  },
  {
    name: 'Gemma 4 26B',
    pull: 'already installed',
    onMac: (names) => names.some((name) => {
      const model = name.toLowerCase()
      return model.includes('gemma') && model.includes('26b')
    }),
    note: 6,
    figures: 7,
    speed: 6,
    memory: 7,
    use: 'Public general tests sit near GPT-oss. On this desk the notes read a step behind.',
  },
  {
    name: 'Gemma 4 12B',
    pull: 'already installed',
    onMac: (names) => names.some((name) => {
      const model = name.toLowerCase()
      return model.includes('gemma') && model.includes('12b')
    }),
    note: 5,
    figures: 6,
    speed: 8,
    memory: 9,
    use: 'Faster and thinner. Not the model for a full local report.',
  },
  {
    name: 'Qwen3.6 35B-A3B',
    pull: 'ollama pull qwen3.6:35b-a3b',
    onMac: (names) => has(names, 'qwen3.6'),
    note: 8,
    figures: 7,
    speed: 8,
    memory: 5,
    use: 'The one worth a trial if this Mac has about 32 GB. Stronger reasoning than GPT-oss 20B on Dec 2026 local boards. Not a finance fine-tune, so try a few names before it replaces the batch.',
  },
  {
    name: 'Qwen3.8 27B',
    pull: 'ollama pull qwen3.8:27b',
    onMac: (names) => has(names, 'qwen3.8'),
    note: 7,
    figures: 7,
    speed: 5,
    memory: 6,
    use: 'Dense and slower. Try it only if 35B-A3B does not fit.',
  },
  {
    name: 'GPT-oss 120B',
    pull: 'ollama pull gpt-oss:120b',
    onMac: (names) => names.some((name) => {
      const model = name.toLowerCase()
      return model.includes('gpt-oss') && model.includes('120')
    }),
    note: 9,
    figures: 8,
    speed: 4,
    memory: 2,
    use: 'Same family as the model you trust, larger. Only if this Mac can hold about 60 GB.',
  },
]

function score(n: number): string {
  return String(n)
}

export function LocalModelGuide() {
  const [installed, setInstalled] = useState<string[]>([])

  useEffect(() => {
    let alive = true
    void listInstalledModels().then((names) => {
      if (alive) setInstalled(names)
    })
    return () => {
      alive = false
    }
  }, [])

  const here = (row: GuideRow) => row.onMac(installed)

  return (
    <section className={`${styles.card} ${styles.tight}`}>
      <h2>Open models</h2>
      <p>
        Scores are 0–10 for a local equity note on this desk. GPT-oss stays the model for the
        watchlist batch. Qwen3.6 35B-A3B is the open model worth installing next, if this Mac has the memory.
      </p>
      <div className={styles.modelTableWrap}>
        <table className={styles.modelTable}>
          <thead>
            <tr>
              <th>Model</th>
              <th>Note</th>
              <th>Figures</th>
              <th>Speed</th>
              <th>Memory</th>
            </tr>
          </thead>
          <tbody>
            {ROWS.map((row) => {
              const on = here(row)
              return (
                <tr key={row.name}>
                  <td>
                    <strong>{row.name}</strong>
                    <span className={on ? styles.modelOn : styles.modelOff}>
                      {on ? 'Installed' : row.pull}
                    </span>
                    <span className={styles.modelUse}>{row.use}</span>
                  </td>
                  <td className={styles.modelScore}>{score(row.note)}</td>
                  <td className={styles.modelScore}>{score(row.figures)}</td>
                  <td className={styles.modelScore}>{score(row.speed)}</td>
                  <td className={styles.modelScore}>{score(row.memory)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p className={styles.meta}>
        Note is the rating and 12-month target. Figures means the model stays with the filing packet.
        Public local checks through 10 Dec 2026. This is not a fresh run on this Mac.
      </p>
    </section>
  )
}
