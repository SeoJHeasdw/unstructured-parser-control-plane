const READ = ['xlsx', 'xlsm', 'pdf', 'txt', 'md', 'csv', 'tsv'];
export const IMAGE_FORMATS = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'];
/** 글자를 읽지 않고 원본만 보관하는 형식. 서버의 library.KEPT와 같아야 한다. */
export const KEPT_FORMATS = [...IMAGE_FORMATS, 'tif', 'tiff', 'docx', 'doc', 'pptx', 'ppt', 'xls', 'hwp', 'hwpx'];
const ALL = [...READ, ...KEPT_FORMATS];
export const UPLOAD_PATTERN = new RegExp('\\.(' + ALL.join('|') + ')$', 'i');
export const UPLOAD_ACCEPT = ALL.map(extension => '.' + extension).join(',');
