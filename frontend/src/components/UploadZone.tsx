import { useRef, useState } from "react";

interface Props {
  uploading: boolean;
  percent: number;
  onUpload: (file: File, name: string) => void;
}

export default function UploadZone({ uploading, percent, onUpload }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [fileName, setFileName] = useState("");

  const submit = (file: File) => {
    if (!file) return;
    const base = file.name.replace(/\.[^.]+$/, "");
    setFileName(file.name);
    onUpload(file, base);
  };

  return (
    <div
      className={`upload-zone ${dragging ? "dragging" : ""} ${uploading ? "busy" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        if (!uploading) setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        if (uploading) return;
        const file = e.dataTransfer.files?.[0];
        if (file) submit(file);
      }}
      onClick={() => !uploading && inputRef.current?.click()}
    >
      <input
        ref={inputRef}
        type="file"
        accept="video/*,.mkv,.mov,.avi,.webm,.m4v"
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) submit(file);
          e.target.value = "";
        }}
      />
      {uploading ? (
        <>
          <div className="upload-title">Загрузка {fileName}</div>
          <div className="upload-progress">
            <div style={{ width: `${percent}%` }} />
          </div>
          <div className="upload-hint">{percent}%</div>
        </>
      ) : (
        <>
          <div className="upload-icon">＋</div>
          <div className="upload-title">Добавить видео</div>
          <div className="upload-hint">MP4, MOV, MKV, AVI, WEBM</div>
        </>
      )}
    </div>
  );
}
