import { describe, expect, it } from 'vitest'
import { moved, share, toReplace, turned, type Block } from './campaigns'

const blocks: Block[] = [{ kind: 'titre', text: 'A' }, { kind: 'texte', text: 'Bonjour {prenom}, code {code}' }]

describe('contenu d’un message', () => {
  it('demande un remplacement aux seuls champs qui peuvent manquer', () => {
    expect(toReplace({ subject: '{etablissement}', blocks })).toEqual(['prenom'])
    expect(toReplace({ subject: 'Depuis le {dernier_passage}', blocks: [] })).toEqual(['dernier_passage'])
  })
  it('déplace un bloc sans en perdre', () => {
    expect(moved(blocks, 0, 1).map((b) => b.kind)).toEqual(['texte', 'titre'])
    expect(moved(blocks, 0, -1)).toBe(blocks)
    expect(moved(blocks, 1, 1)).toBe(blocks)
  })
  it('garde le texte quand la nature change, pas le lien', () => {
    const button = turned(blocks[0], 'bouton')
    expect(button).toEqual({ kind: 'bouton', text: 'A', url: '' })
    expect(turned({ ...button, url: 'https://x.example' }, 'texte')).toEqual({ kind: 'texte', text: 'A' })
  })
  it('ne divise pas par zéro', () => {
    expect(share(1, 0)).toBe('')
    expect(share(1, 3).replace(/\s/g, ' ')).toBe('33,3 %')
  })
})
