import { navigation } from '../config/navigation'
import { copy } from '../config/copy'
import type { ScreenId } from '../domain/models'
import { features } from '../config/features'
export function BottomNav({ current, onNavigate }: { current: ScreenId; onNavigate: (screen: Exclude<ScreenId, 'details'>) => void }) { const visible = navigation.filter((item) => item.id !== 'stats' || features.showStats).filter((item) => item.id !== 'profile' || features.showProfile); return <nav className="bottom-nav">{visible.map((item) => <button className={current === item.id ? 'active' : ''} key={item.id} onClick={() => onNavigate(item.id)}>{copy[item.labelKey]}</button>)}</nav> }
