/** Photos prises et pas encore envoyées : trop lourdes pour localStorage, elles vont dans IndexedDB. */
const NAME = 'nodinno-work'
const TABLE = 'photos'
type Kept = { bytes: ArrayBuffer; type: string }

const answer = <T>(asked: IDBRequest<T>) => new Promise<T>((resolve, reject) => {
  asked.onsuccess = () => resolve(asked.result)
  asked.onerror = () => reject(asked.error)
})

async function table<T>(mode: IDBTransactionMode, act: (rows: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const opening = indexedDB.open(NAME, 1)
  opening.onupgradeneeded = () => { opening.result.createObjectStore(TABLE) }
  const base = await answer(opening)
  try {
    const change = base.transaction(TABLE, mode)
    // Gardée pour de bon quand la transaction est finie, pas avant.
    const ended = new Promise<void>((resolve, reject) => {
      change.oncomplete = () => resolve()
      change.onabort = () => reject(change.error)
    })
    const [found] = await Promise.all([answer(act(change.objectStore(TABLE))), ended])
    return found
  } finally {
    base.close()
  }
}

export async function keepPhoto(id: string, file: Blob) {
  const kept: Kept = { bytes: await file.arrayBuffer(), type: file.type }
  await table('readwrite', (rows) => rows.put(kept, id))
}
export async function keptPhoto(id: string): Promise<Blob | null> {
  const found = await table<Kept | undefined>('readonly', (rows) => rows.get(id))
  return found ? new Blob([found.bytes], { type: found.type }) : null
}
export const dropPhoto = (id: string) => table('readwrite', (rows) => rows.delete(id))
