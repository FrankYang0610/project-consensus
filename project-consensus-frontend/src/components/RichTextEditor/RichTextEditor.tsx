'use client';

import { useEffect, useState } from 'react';
import { CKEditor } from '@ckeditor/ckeditor5-react';
import 'ckeditor5/ckeditor5.css';
import './RichTextEditor.css';
import {
  ClassicEditor,
  Essentials,
  Paragraph,
  Heading,
  Bold,
  Italic,
  Underline,
  Strikethrough,
  Link,
  List,
  Indent,
  IndentBlock,
  BlockQuote,
  CodeBlock,
  Table,
  TableToolbar,
  Image,
  ImageToolbar,
  ImageCaption,
  ImageStyle,
  ImageResize,
  ImageUpload,
  PictureEditing,
} from 'ckeditor5';
import type { EditorConfig, FileLoader, ModelDocumentChangeEvent, UploadAdapter, ViewDocumentClipboardInputEvent } from 'ckeditor5';
import { uploadImage } from '@/lib/api/api-utils';
import { useI18n } from '@/hooks/use-i18n';

type RichTextEditorProps = {
  value: string;
  disabled?: boolean;
  onChange: (html: string) => void;
  placeholder?: string;
  disableImages?: boolean;
  onUploadingChange?: (uploading: boolean) => void;
};

const basePlugins: NonNullable<EditorConfig['plugins']> = [
  Essentials,
  Paragraph,
  Heading,
  Bold,
  Italic,
  Underline,
  Strikethrough,
  Link,
  List,
  Indent,
  IndentBlock,
  BlockQuote,
  CodeBlock,
  Table,
  TableToolbar,
];

// Image plugins (only included when images are allowed)
const imagePlugins: NonNullable<EditorConfig['plugins']> = [
  Image,
  ImageToolbar,
  ImageCaption,
  ImageStyle,
  ImageResize,
  ImageUpload,
  PictureEditing,
];

const formatting = [
  'heading', '|',
  'bold', 'italic', 'underline', 'strikethrough', 'link', '|',
  'bulletedList', 'numberedList', 'outdent', 'indent', '|',
  'blockQuote', 'codeBlock', '|', 'insertTable',
];

// CKEditor replaces a selected image with an upload placeholder immediately.
// Undo just that replacement on failure, keeping later edits in the document.
function imageAdapter(editor: ClassicEditor, loader: FileLoader, onFailure: () => void): UploadAdapter {
  const document = editor.model.document;
  const selected = document.selection.getSelectedElement();
  if (selected?.hasAttribute('src') && !selected.hasAttribute('uploadId')) {
    document.once<ModelDocumentChangeEvent>('change:data', (_event, batch) => {
      if (!batch.isUndoable || selected.root.rootName !== '$graveyard') return;
      loader.on('change:status', () => {
        if (loader.status === 'error') {
          // Undo removes the placeholder before CKEditor can display the warning.
          onFailure();
          editor.execute('undo', batch);
        }
      });
    });
  }

  const controller = new AbortController();
  return {
    async upload() {
      const file = await loader.file;
      if (!file) throw new DOMException('Upload cancelled', 'AbortError');
      const { url } = await uploadImage(file, 'images', controller.signal);
      return { default: url };
    },
    abort: () => controller.abort(),
  };
}

export default function RichTextEditor({
  value, onChange, placeholder, disabled, disableImages = false, onUploadingChange,
}: RichTextEditorProps) {
  const { t } = useI18n();
  const [imageError, setImageError] = useState<string>();
  const config: EditorConfig = {
    licenseKey: process.env.NEXT_PUBLIC_CKEDITOR_LICENSE_KEY ?? 'GPL',
    plugins: disableImages ? basePlugins : [...basePlugins, ...imagePlugins],
    toolbar: ['undo', 'redo', '|', ...(disableImages ? [] : ['uploadImage', '|']), ...formatting],
    placeholder,
    image: {
      toolbar: [
        'toggleImageCaption', 'imageTextAlternative', '|',
        'imageStyle:inline', 'imageStyle:block', 'imageStyle:side', '|', 'resizeImage',
      ],
      upload: { types: ['jpeg', 'png', 'gif', 'webp'] },
    },
    table: { contentToolbar: ['tableColumn', 'tableRow', 'mergeTableCells'] },
  };

  useEffect(() => {
    if (!imageError) return;
    const timer = setTimeout(() => setImageError(undefined), 5000);
    return () => clearTimeout(timer);
  }, [imageError]);

  function handleEditorReady(editor: ClassicEditor) {
    if (disableImages) {
      editor.editing.view.document.on<ViewDocumentClipboardInputEvent>('clipboardInput', (event, { dataTransfer }) => {
        const hasImage = dataTransfer.files.some(file => file.type.startsWith('image/'));
        if (hasImage || /<img\b/i.test(dataTransfer.getData('text/html'))) {
          event.stop();
          setImageError('editor.imagesNotAllowed');
        }
      }, { priority: 'high' });
      return;
    }
    const failed = () => setImageError('settings.profile.uploadFailed');
    editor.plugins.get('FileRepository').createUploadAdapter = loader => imageAdapter(editor, loader, failed);
    editor.plugins.get('PendingActions').on('change:hasAny', (_event, _key, pending) => {
      onUploadingChange?.(pending);
    });
    editor.plugins.get('Notification').on('show:warning:upload', event => {
      event.stop();
      failed();
    }, { priority: 'high' });
  }

  return (
    <div className="w-full min-w-0">
      {!disableImages && <p className="mb-2 text-xs text-muted-foreground">{t('common.imageUploadNotice')}</p>}
      {imageError && <p role="alert" className="text-sm text-destructive">{t(imageError)}</p>}
      <CKEditor
        editor={ClassicEditor}
        config={config}
        data={value}
        disabled={disabled}
        onChange={(_, editor) => onChange(editor.getData())}
        onReady={handleEditorReady}
      />
    </div>
  );
}
