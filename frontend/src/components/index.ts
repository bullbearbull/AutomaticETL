/**
 * Shared components. Tabs import from here:
 * `import { Button, Workspace } from '../../components/index.ts';`
 *
 * The base styles come first: the build may put the components in a file of
 * their own, and the components' rules must still follow the base rules.
 */
import '../styles/tokens.css';
import '../styles/base.css';

export { AppTabs, type AppTabItem, type AppTabsProps } from './AppTabs/AppTabs.tsx';
export { activityBadge, activityStatus, type AppTabStatus } from './AppTabs/appTabStatus.ts';
export { Button, type ButtonProps } from './Button/Button.tsx';
export { ComingSoon, type ComingSoonProps } from './ComingSoon/ComingSoon.tsx';
export { ConfirmDialog, type ConfirmAction, type ConfirmDialogProps } from './ConfirmDialog/ConfirmDialog.tsx';
export { DataTable, type DataTableProps, type DataTableSpanCell } from './DataTable/DataTable.tsx';
export { Details, type DetailsProps } from './Details/Details.tsx';
export { ErrorNotice, type ErrorNoticeContent, type ErrorNoticeProps } from './ErrorNotice/ErrorNotice.tsx';
export { HandoffButtons, type HandoffButtonsProps } from './ErrorNotice/HandoffButtons.tsx';
export { UploadNotices, type UploadNoticesProps } from './ErrorNotice/UploadNotices.tsx';
export { FileDropZone, type FileDropZoneProps } from './FileDropZone/FileDropZone.tsx';
export {
  FileHistoryList,
  type FileHistoryListCopy,
  type FileHistoryListProps,
} from './FileHistoryList/FileHistoryList.tsx';
export { Icon, type IconName, type IconProps } from './Icon/Icon.tsx';
export { MarkdownView, type MarkdownViewProps } from './MarkdownView/MarkdownView.tsx';
export { StartScreen, type StartScreenProps } from './StartScreen/StartScreen.tsx';
export { StatusBar, type StatusBarProps, type StatusTone } from './StatusBar/StatusBar.tsx';
export { StepIndicator, type StepIndicatorProps, type StepNumber } from './StepIndicator/StepIndicator.tsx';
export { StorageNote, type StorageNoteProps } from './StorageNote/StorageNote.tsx';
export { TrustBadge } from './TrustBadge/TrustBadge.tsx';
export { VisuallyHidden, type VisuallyHiddenProps } from './VisuallyHidden/VisuallyHidden.tsx';
export { Workspace, type WorkspaceProps } from './Workspace/Workspace.tsx';
export { tabStatusHeight } from './Workspace/statusHeight.ts';
