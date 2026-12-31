import { MantineProvider } from '@mantine/core'
import { act, fireEvent, render, screen } from '@testing-library/react'
import * as chai from 'chai'
import { themeKobo } from '#/theme'
import Menu from './Menu'

// jsdom has no ResizeObserver, but Mantine's dropdown needs one to mount.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
global.ResizeObserver = ResizeObserverStub

const REASON = 'Team transfer in progress'

function renderMenu(disabledReason: string | undefined, onClick = jest.fn(), onClose = jest.fn()) {
  render(
    <MantineProvider theme={themeKobo} env='test'>
      <Menu defaultOpened onClose={onClose}>
        <Menu.Target>
          <button type='button'>Open</button>
        </Menu.Target>
        <Menu.Dropdown>
          <Menu.Item>First</Menu.Item>
          <Menu.Item disabledReason={disabledReason} onClick={onClick}>
            Make owner
          </Menu.Item>
          <Menu.Item component='a' href='#somewhere' disabledReason={disabledReason}>
            Link
          </Menu.Item>
          <Menu.Item disabled disabledReason={disabledReason}>
            Disabled
          </Menu.Item>
        </Menu.Dropdown>
      </Menu>
    </MantineProvider>,
  )
  return { onClick, onClose }
}

const getItem = (name: string) => screen.getByRole('menuitem', { name })

describe('MenuItem', () => {
  it('should be reachable with the arrow keys and show its reason on focus', async () => {
    renderMenu(REASON)

    getItem('First').focus()
    fireEvent.keyDown(getItem('First'), { key: 'ArrowDown' })

    chai.expect(document.activeElement).to.equal(getItem('Make owner'))
    chai.expect((await screen.findByRole('tooltip')).textContent).to.equal(REASON)
  })

  it('should be reachable with the arrow keys when `disabled` is passed along with a reason', () => {
    renderMenu(REASON)

    act(() => getItem('Link').focus())
    fireEvent.keyDown(getItem('Link'), { key: 'ArrowDown' })

    chai.expect(document.activeElement).to.equal(getItem('Disabled'))
  })

  it('should be described by its reason before the tooltip opens', () => {
    renderMenu(REASON)

    const item = getItem('Make owner')
    chai.expect(screen.queryByRole('tooltip')).to.equal(null)
    chai.expect(item.getAttribute('aria-disabled')).to.equal('true')
    chai.expect(document.getElementById(item.getAttribute('aria-describedby')!)?.textContent).to.equal(REASON)
  })

  it('should block clicks and keep the menu open when it has a reason', () => {
    const { onClick, onClose } = renderMenu(REASON)

    fireEvent.click(getItem('Make owner'))
    // `fireEvent` returns false when the default action, here navigation, was prevented
    chai.expect(fireEvent.click(getItem('Link'))).to.equal(false)

    chai.expect(onClick.mock.calls.length).to.equal(0)
    chai.expect(onClose.mock.calls.length).to.equal(0)
  })

  it('should be a regular item without a reason', () => {
    const { onClick, onClose } = renderMenu(undefined)

    const item = getItem('Make owner')
    chai.expect(item.hasAttribute('aria-disabled')).to.equal(false)
    chai.expect(item.hasAttribute('aria-describedby')).to.equal(false)
    fireEvent.click(item)

    chai.expect(onClick.mock.calls.length).to.equal(1)
    chai.expect(onClose.mock.calls.length).to.equal(1)
  })
})
