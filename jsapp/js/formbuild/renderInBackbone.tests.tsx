import { act, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect } from 'chai'
import { koboMatrixParser } from '#/components/formBuilder/formBuilderUtils'
import { renderKobomatrix } from './renderInBackbone'

const MATRIX_KUID = 'matrixKuid'
const ROWS_LIST = 'matrix_rows'
const OPTIONS_LIST = 'options'

interface TestChoice {
  $kuid: string
  name: string
  label: string
  order?: number | string
}

/** Labels are in reverse alphabetical order, so sorting by label is noticed. */
const getChoices = (prefix: string, count: number): TestChoice[] =>
  Array.from({ length: count }, (_, index) => ({
    $kuid: `${prefix}${index}`,
    name: `${prefix}_${index}`,
    label: `${prefix} ${String.fromCharCode(90 - index)}`,
  }))

const renderMatrix = (rows: TestChoice[], options: TestChoice[]) => {
  const toList = (choices: TestChoice[]) => ({ options: choices.map((choice) => ({ attributes: { ...choice } })) })
  const column = {
    $kuid: 'columnKuid',
    name: 'column',
    $autoname: 'column',
    label: 'Column',
    select_from_list_name: OPTIONS_LIST,
  }
  const model = {
    items: { [ROWS_LIST]: toList(rows), [OPTIONS_LIST]: toList(options) },
    getValue: () => 'Matrix',
    toJSON: () => ({ $kuid: MATRIX_KUID, 'kobo--matrix_list': ROWS_LIST }),
    _kobomatrix_cols: () => [{ get: () => ({ get: () => 'select_one' }), toJSON: () => ({ ...column }) }],
  }
  const element = document.createElement('div')
  document.body.replaceChildren(element)
  act(() => renderKobomatrix({ model }, { get: () => element }))
}

const getDisplayedRows = () =>
  Array.from(document.querySelectorAll('.matrix-items__itemattr--label label')).map((label) => label.textContent)

const getSavedChoices = (listName: string) => {
  const source = JSON.stringify({ survey: [{ type: 'kobomatrix', $kuid: MATRIX_KUID }], choices: [] })
  const { choices } = JSON.parse(koboMatrixParser({ source }).source!)
  return choices.filter((choice: any) => choice.list_name === listName).map((choice: any) => choice.name)
}

const names = (choices: TestChoice[]) => choices.map((choice) => choice.name)
const labels = (choices: TestChoice[]) => choices.map((choice) => choice.label)

describe('renderKobomatrix', () => {
  beforeEach(() => localStorage.clear())

  it('should keep the order of choices that have no `order`', () => {
    const rows = getChoices('row', 12)
    const options = getChoices('option', 12)
    renderMatrix(rows, options)

    expect(getDisplayedRows()).to.deep.equal(labels(rows))
    expect(getSavedChoices(ROWS_LIST)).to.deep.equal(names(rows))
    expect(getSavedChoices(OPTIONS_LIST)).to.deep.equal(names(options))
  })

  it('should put choices saved out of order back in `order`', () => {
    const rows = getChoices('row', 12).map((row, index) => ({ ...row, order: String(index + 1) }))
    renderMatrix([...rows].reverse(), getChoices('option', 2))

    expect(getDisplayedRows()).to.deep.equal(labels(rows))
    expect(getSavedChoices(ROWS_LIST)).to.deep.equal(names(rows))
  })

  it('should put a choice with `order` after the older ones without it', () => {
    const rows = getChoices('row', 12)
    renderMatrix([{ ...rows[11], order: 1 }, ...rows.slice(0, 11)], getChoices('option', 2))

    expect(getDisplayedRows()).to.deep.equal(labels(rows))
  })

  it('should add a new row at the end', async () => {
    const rows = getChoices('row', 12)
    renderMatrix(rows, getChoices('option', 12))

    await userEvent.click(within(document.body).getByTitle('Add new row'))

    expect(getDisplayedRows()).to.deep.equal([...labels(rows), 'Row'])
    expect(getSavedChoices(ROWS_LIST).slice(0, 12)).to.deep.equal(names(rows))
  })
})
