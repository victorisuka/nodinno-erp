const SIDE = 2000
const ENOUGH = 1_000_000

/** Photo réduite dans l'appareil : un téléphone dépasse vite 5 Mo, et le réseau est lent. */
export async function shrink(file: File): Promise<File> {
  if (!file.type.startsWith('image/') || file.size <= ENOUGH) return file
  try {
    const image = await createImageBitmap(file)
    const ratio = Math.min(1, SIDE / Math.max(image.width, image.height))
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(image.width * ratio)
    canvas.height = Math.round(image.height * ratio)
    canvas.getContext('2d')!.drawImage(image, 0, 0, canvas.width, canvas.height)
    image.close()
    const blob = await new Promise<Blob | null>((resolve) => { canvas.toBlob(resolve, 'image/jpeg', 0.85) })
    return blob && blob.size < file.size ? new File([blob], 'photo.jpg', { type: 'image/jpeg' }) : file
  } catch {
    // Image illisible ici : le serveur dira ce qui ne va pas.
    return file
  }
}
