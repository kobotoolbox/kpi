import type { Meta, StoryObj } from '@storybook/react-webpack5'
import type { ComponentProps } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import { withMinHeightWrapper } from '#/storybookUtils'
import ActionIcon from './ActionIcon'
import ButtonNew from './ButtonNew'
import Menu from './Menu'
import Icon from './icon'

type StoryArgs = ComponentProps<typeof Menu> & {
  onDeleteClick?: () => void
  onDisabledClick?: () => void
  ['data-testid']?: string
}

type Story = StoryObj<StoryArgs>

const meta = {
  title: 'Design system/Menu',
  component: Menu,
  decorators: [
    withMinHeightWrapper(360, {
      display: 'flex',
      justifyContent: 'center',
      alignItems: 'flex-start',
    }),
  ],
  argTypes: {
    width: {
      control: 'number',
      description: 'Dropdown width in px',
    },
    position: {
      control: 'select',
      options: ['bottom-start', 'bottom-end', 'top-start', 'top-end', 'right-start', 'left-start'],
      description: 'Dropdown position relative to target',
    },
    withinPortal: {
      control: 'boolean',
      description: 'Render dropdown in portal',
    },
    closeOnItemClick: {
      control: 'boolean',
      description: 'Close dropdown after an item click',
    },
  },
  parameters: {
    a11y: { disable: true },
  },
} satisfies Meta<StoryArgs>

export default meta

export const Default: Story = {
  args: {
    width: 220,
    position: 'bottom-end',
    withinPortal: false,
    closeOnItemClick: true,
  },
  render: (args) => {
    return (
      <Menu {...args}>
        <Menu.Target>
          <ActionIcon iconName='more' size='md' variant='transparent' aria-label='Open menu' />
        </Menu.Target>

        <Menu.Dropdown>
          <Menu.Item leftSection={<Icon name='edit' size='s' />}>Edit</Menu.Item>
          <Menu.Item leftSection={<Icon name='document' size='s' />}>Duplicate</Menu.Item>
          <Menu.Divider />
          <Menu.Item leftSection={<Icon name='close' size='s' />}>Delete</Menu.Item>
        </Menu.Dropdown>
      </Menu>
    )
  },
}

export const DisabledReason: Story = {
  args: {
    width: 220,
    withinPortal: false,
    onDisabledClick: fn(),
  },
  render: ({ onDisabledClick, ...args }) => {
    return (
      <Menu {...args}>
        <Menu.Target>
          <ActionIcon iconName='more' size='md' variant='transparent' aria-label='Open menu' />
        </Menu.Target>

        <Menu.Dropdown>
          <Menu.Item leftSection={<Icon name='edit' size='s' />}>Edit</Menu.Item>
          <Menu.Item
            leftSection={<Icon name='user' size='s' />}
            disabledReason='Team transfer in progress'
            onClick={onDisabledClick}
          >
            Make owner
          </Menu.Item>
          <Menu.Item
            component='a'
            href='#disabled-link'
            leftSection={<Icon name='download' size='s' />}
            disabledReason='Nothing to download'
          >
            Download
          </Menu.Item>
          <Menu.Item leftSection={<Icon name='close' size='s' />}>Delete</Menu.Item>
        </Menu.Dropdown>
      </Menu>
    )
  },
  play: async ({ args, canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Open menu' }))
    const buttonItem = await canvas.findByRole('menuitem', { name: 'Make owner' })
    const linkItem = canvas.getByRole('menuitem', { name: 'Download' })

    canvas.getByRole('menuitem', { name: 'Edit' }).focus()
    await userEvent.keyboard('{ArrowDown}')
    await expect(buttonItem).toHaveFocus()
    await userEvent.keyboard('{Enter}[Space]')
    await expect(args.onDisabledClick).not.toHaveBeenCalled()

    await userEvent.keyboard('{ArrowDown}')
    await expect(linkItem).toHaveFocus()
    await userEvent.keyboard('{Enter}[Space]')
    await expect(window.location.hash).not.toBe('#disabled-link')

    // Still focused, so neither item closed the menu
    await expect(linkItem).toHaveFocus()
  },
}

export const TestDangerAction: Story = {
  args: {
    width: 220,
    withinPortal: false,
    closeOnItemClick: true,
    onDeleteClick: fn(),
    'data-testid': 'Menu-danger-test',
  },
  render: ({ onDeleteClick, 'data-testid': testId, ...args }) => {
    return (
      <Menu {...args}>
        <Menu.Target>
          <ButtonNew leftIcon='angle-down' size='md' variant='danger-secondary'>
            Test me now
          </ButtonNew>
        </Menu.Target>

        <Menu.Dropdown>
          <Menu.Item leftSection={<Icon name='help' size='s' />}>Maybe delete</Menu.Item>
          <Menu.Divider />
          <Menu.Item leftSection={<Icon name='close' size='s' />} variant='danger'>
            Maybe possibly delete
          </Menu.Item>
          <Menu.Item
            leftSection={<Icon name='trash' size='s' />}
            onClick={onDeleteClick}
            data-testid={testId}
            variant='danger'
          >
            Delete
          </Menu.Item>
        </Menu.Dropdown>
      </Menu>
    )
  },
  play: async ({ args, canvasElement }) => {
    const canvas = within(canvasElement)
    const page = within(canvasElement.ownerDocument.body)
    await userEvent.click(canvas.getByRole('button', { name: /test me now/i }))
    await userEvent.click(await page.findByTestId(args['data-testid']!))
    await expect(args.onDeleteClick).toHaveBeenCalledTimes(1)
  },
}
