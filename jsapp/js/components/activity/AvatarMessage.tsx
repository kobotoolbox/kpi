import { getTextContentOnly } from '#/utils'
import Avatar from '../common/avatar'
import styles from './AvatarMessage.module.scss'

interface AvatarMessageProps {
  message: string
  username: string
  onShowDetails?: () => void
}

const AvatarMessage = ({ message, username, onShowDetails }: AvatarMessageProps) => {
  return (
    <>
      <div className={styles.activityMessage} title={getTextContentOnly(message)}>
        <Avatar size='s' username={username} />
        <span dangerouslySetInnerHTML={{ __html: message }} />
      </div>

      {onShowDetails && (
        <button className={styles.seeDetailsButton} onClick={onShowDetails}>
          {t('See details')}
        </button>
      )}
    </>
  )
}

export default AvatarMessage
