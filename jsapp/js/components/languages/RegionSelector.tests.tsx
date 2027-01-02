import { MantineProvider } from '@mantine/core'
import { render } from '@testing-library/react'
import { expect } from 'chai'
import type { Language } from '#/api/models/language'
import { useLanguagesRetrieve } from '#/api/react-query/other'
import RegionSelector from './RegionSelector'

jest.mock('#/api/react-query/other', () => {
  return {
    getLanguagesRetrieveQueryKey: jest.fn((code: string) => ['languages', code]),
    useLanguagesRetrieve: jest.fn(),
  }
})

// jsdom has no ResizeObserver, but Mantine's dropdown ScrollArea needs one to mount.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
global.ResizeObserver = ResizeObserverStub

const useLanguagesRetrieveMock = useLanguagesRetrieve as jest.MockedFunction<typeof useLanguagesRetrieve>

const NORWEGIAN: Language = {
  name: 'Norwegian',
  code: 'no',
  featured: false,
  regions: [{ code: 'no-NO', name: 'Norway' }],
  transcription_services: { gemini: { 'no-NO': 'nb-NO' }, goog: { 'no-NO': 'no-NO' } },
  translation_services: { goog: { no: 'no' } },
}

describe('RegionSelector', () => {
  it('returns our region code when the service uses another code', () => {
    useLanguagesRetrieveMock.mockReturnValue({
      data: { status: 200, data: NORWEGIAN },
      isLoading: false,
      isError: false,
    } as ReturnType<typeof useLanguagesRetrieve>)
    const onRegionChange = jest.fn()

    render(
      <MantineProvider>
        <RegionSelector
          rootLanguage='no'
          serviceCode='gemini'
          serviceType='transcription'
          onRegionChange={onRegionChange}
        />
      </MantineProvider>,
    )

    expect(onRegionChange.mock.lastCall).to.deep.equal(['no-NO'])
  })
})
