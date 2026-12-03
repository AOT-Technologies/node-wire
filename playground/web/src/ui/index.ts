// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The component library. Screens import from here only. Catalogue: /playground/kit.
export { Icon, ICON_NAMES, type IconName, type IconProps } from './Icon';
export { Text, type TextProps, type TextRole, type TextTone } from './Text';
export { Stack, Inline, Grid, type Space, type StackProps, type InlineProps, type GridProps } from './layout';
export { ThemeScope, usePortalContainer, type ThemeScopeProps } from './ThemeScope';
export {
  Button, LinkButton, TextLink, IconButton,
  type ButtonProps, type ButtonVariant, type ControlSize, type LinkButtonProps, type TextLinkProps, type IconButtonProps,
} from './Button';
export {
  TextInput, SecretInput, SearchInput, TextArea, Field, NativeSelect,
  type TextInputProps, type SecretInputProps, type SearchInputProps, type TextAreaProps, type FieldProps, type NativeSelectProps,
} from './inputs';
export {
  Switch, SwitchChip, CheckboxRow, RadioGroup, Segmented,
  type SwitchProps, type SwitchChipProps, type CheckboxRowProps, type RadioGroupProps, type SegmentedProps,
} from './toggles';
export { Tabs, TabPanel, type TabsProps } from './Tabs';
export {
  Chip, StatusDot, StatusIcon, StatusLine, Spinner, RUN_STATUS_WORD,
  type Status, type DotStatus, type RunStatus, type ChipProps, type ChipTone, type StatusDotProps, type StatusIconProps, type StatusLineProps, type SpinnerProps,
} from './status';
export {
  Card, Tile, Callout, InlineStatus, EmptyState, Disclosure, KeyValue,
  type CardProps, type TileProps, type CalloutProps, type CalloutKind, type InlineStatusProps, type EmptyStateProps, type DisclosureProps, type KeyValueProps,
} from './surfaces';
export { CodeBlock, CopyButton, useCopy, type CodeBlockProps } from './CodeBlock';
export { JsonTree, type JsonTreeProps } from './JsonTree';
export { LiveLog, DropZone, type LiveLogProps, type DropZoneProps } from './feeds';
export { OptionButton, type OptionButtonProps } from './OptionButton';
export { Breadcrumb, Stepper, ListRow, type BreadcrumbProps, type StepperProps, type ListRowProps } from './nav';
export { DataTable, type DataTableProps, type DataTableColumn } from './DataTable';
export { Select, type SelectProps, type SelectItem } from './Select';
export { DeferredSelect } from './DeferredSelect';
export {
  Menu, Popover, Combobox,
  type MenuProps, type MenuItem, type PopoverProps, type ComboboxProps, type ComboboxItem,
} from './overlays';
export { Dialog, AlertDialog, type DialogProps, type AlertDialogProps } from './Dialog';
export { ZoomControls, type ZoomControlsProps } from './ZoomControls';
export { ErrorView, errorSummary, attemptsText, type ErrorViewProps, type NwError } from './ErrorView';
