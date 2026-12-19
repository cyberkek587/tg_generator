import { useMemo, useState } from "react";
import {
    DndContext,
    PointerSensor,
    closestCenter,
    useSensor,
    useSensors,
} from "@dnd-kit/core";
import {
    SortableContext,
    rectSortingStrategy,
    useSortable,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import PhotoTile from "../components/PhotoTile";
import EmptyState from "../components/EmptyState";
import Grip from "../components/Grip";
import { useApp } from "../App";
import { type Photo } from "../state/store";
import {
    editFromCrop,
    makeThumbUrl,
    renderEdit,
    rotateRect,
} from "../lib/compress";
import { showConfirmBox } from "../lib/popup";
import { tg } from "../tg";

type Props = {
    onAdd: (files: File[]) => Promise<void>;
    onOpenEditor: (id: string) => void;
};

function SortableTile({
    photo,
    index,
    gray,
    onOpen,
}: {
    photo: Photo;
    index: number;
    gray: boolean;
    onOpen: () => void;
}) {
    const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition } =
        useSortable({ id: photo.id });
    return (
        <div
            ref={setNodeRef}
            style={{ transform: CSS.Transform.toString(transform), transition }}
        >
            {/* touch-action: none только на ручке: свайп по фото прокручивает список, а не тянет плитку */}
            <PhotoTile
                photo={photo}
                index={index}
                gray={gray}
                onClick={onOpen}
                handle={
                    <span
                        ref={setActivatorNodeRef}
                        {...attributes}
                        {...listeners}
                        aria-label={`Перетащить фото ${index + 1}`}
                        className="absolute bottom-1 right-1 flex h-8 w-8 cursor-grab touch-none select-none items-center justify-center rounded-md bg-black/60 text-white active:cursor-grabbing"
                    >
                        <Grip className="opacity-100" />
                    </span>
                }
            />
        </div>
    );
}

const toolbarButton = "rounded-lg px-2.5 py-1 text-sm";

export default function Grid({ onAdd, onOpenEditor }: Props) {
    const { state, dispatch, removePhoto, reorder } = useApp();
    const [selectMode, setSelectMode] = useState(false);
    const [selection, setSelection] = useState<Set<string>>(new Set());
    const [busy, setBusy] = useState(false);

    const sensors = useSensors(
        useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    );
    const ids = useMemo(
        () => state.photos.map((photo) => photo.id),
        [state.photos],
    );
    const gray = !state.settings.color;
    const allSelected =
        state.photos.length > 0 && selection.size === state.photos.length;

    const pick = async (files: FileList | null) => {
        if (!files?.length) return;
        setBusy(true);
        try {
            await onAdd(Array.from(files));
        } finally {
            setBusy(false);
        }
    };

    const exitSelect = () => {
        setSelectMode(false);
        setSelection(new Set());
    };

    const toggle = (id: string) => {
        tg?.HapticFeedback?.selectionChanged();
        setSelection((previous) => {
            const next = new Set(previous);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
        });
    };

    const removeSelected = async () => {
        if (!selection.size) return;
        const ok = await showConfirmBox(
            `Удалить ${selection.size} фото из отчёта?`,
        );
        if (!ok) return;
        selection.forEach((id) => removePhoto(id));
        exitSelect();
    };

    const rotateSelected = async () => {
        if (!selection.size) return;
        setBusy(true);
        try {
            for (const id of selection) {
                const photo = state.photos.find((item) => item.id === id);
                if (!photo) continue;
                const current = editFromCrop(photo.crop);
                const rotation = (current.rotation + 90) % 360;
                const rect = rotateRect(current.rect, true);
                try {
                    const result = await renderEdit(
                        photo.original,
                        rect,
                        rotation,
                    );
                    const thumbUrl = makeThumbUrl(result.thumb);
                    URL.revokeObjectURL(photo.thumbUrl);
                    dispatch({
                        type: "updatePhoto",
                        id,
                        patch: {
                            crop: { ...rect, rotation },
                            edited: result.compressed,
                            compressed: result.compressed,
                            thumbUrl,
                            status: "ready",
                        },
                    });
                } catch {
                    // фото останется как есть
                }
            }
        } finally {
            setBusy(false);
        }
    };

    const fileInput = (
        <input
            type="file"
            accept="image/*"
            multiple
            className="hidden"
            onChange={(event) => void pick(event.target.files)}
        />
    );

    return (
        <div className="flex flex-1 flex-col gap-3 overflow-y-auto px-4 pb-24 pt-3">
            <input
                value={state.title}
                onChange={(event) =>
                    dispatch({ type: "title", title: event.target.value })
                }
                placeholder="Заголовок отчёта (необязательно)"
                className="w-full rounded-xl px-3 py-2 text-base"
                style={{
                    background: "var(--app-secondary)",
                    color: "var(--app-text)",
                }}
            />

            {state.photos.length > 0 && (
                <div
                    className="flex items-center justify-between gap-2 text-sm"
                    style={{ color: "var(--app-hint)" }}
                >
                    <span className="shrink-0">{state.photos.length} фото</span>
                    {selectMode ? (
                        <div className="flex gap-2">
                            <button
                                type="button"
                                className={toolbarButton}
                                style={{
                                    background: "var(--app-secondary)",
                                    color: "var(--app-text)",
                                }}
                                onClick={() =>
                                    setSelection(
                                        allSelected ? new Set() : new Set(ids),
                                    )
                                }
                            >
                                {allSelected ? "Снять все" : "Все"}
                            </button>
                            <button
                                type="button"
                                className={toolbarButton}
                                style={{
                                    background: "var(--app-button)",
                                    color: "var(--app-button-text)",
                                }}
                                onClick={exitSelect}
                            >
                                Готово
                            </button>
                        </div>
                    ) : (
                        <div className="flex gap-2">
                            <label
                                className={`${toolbarButton} cursor-pointer`}
                                style={{
                                    background: "var(--app-secondary)",
                                    color: "var(--app-text)",
                                }}
                            >
                                {busy ? "Обработка…" : "Добавить"}
                                {fileInput}
                            </label>
                            <button
                                type="button"
                                className={toolbarButton}
                                style={{
                                    background: "var(--app-secondary)",
                                    color: "var(--app-text)",
                                }}
                                onClick={() => setSelectMode(true)}
                            >
                                Выбрать
                            </button>
                            <button
                                type="button"
                                className={toolbarButton}
                                style={{
                                    background: "var(--app-secondary)",
                                    color: "var(--app-text)",
                                }}
                                onClick={() =>
                                    dispatch({
                                        type: "screen",
                                        screen: "settings",
                                    })
                                }
                            >
                                Настройки
                            </button>
                        </div>
                    )}
                </div>
            )}

            {selectMode && (
                <div className="flex gap-2 text-sm">
                    <button
                        type="button"
                        disabled={!selection.size}
                        className="flex-1 rounded-xl py-2 font-semibold disabled:opacity-40"
                        style={{
                            background: "var(--app-destructive)",
                            color: "#fff",
                        }}
                        onClick={() => void removeSelected()}
                    >
                        Удалить ({selection.size})
                    </button>
                    <button
                        type="button"
                        disabled={!selection.size || busy}
                        className="flex-1 rounded-xl py-2 font-semibold disabled:opacity-40"
                        style={{
                            background: "var(--app-secondary)",
                            color: "var(--app-text)",
                        }}
                        onClick={() => void rotateSelected()}
                    >
                        {busy
                            ? "Поворачиваю…"
                            : `Повернуть ↻ (${selection.size})`}
                    </button>
                </div>
            )}

            {!state.photos.length ? (
                <EmptyState
                    title="Пока нет фото"
                    hint="Добавьте одно или несколько фото — их можно перетаскивать и кадрировать."
                >
                    <label
                        className="w-full max-w-xs cursor-pointer rounded-xl px-4 py-3 text-center font-semibold"
                        style={{
                            background: "var(--app-button)",
                            color: "var(--app-button-text)",
                        }}
                    >
                        {busy ? "Обработка…" : "Выбрать фото"}
                        {fileInput}
                    </label>
                </EmptyState>
            ) : selectMode ? (
                <>
                    <div
                        className="text-xs"
                        style={{ color: "var(--app-hint)" }}
                    >
                        Нажимайте на фото, чтобы выбрать
                    </div>
                    <div className="grid grid-cols-3 gap-2">
                        {state.photos.map((photo, index) => (
                            <PhotoTile
                                key={photo.id}
                                photo={photo}
                                index={index}
                                gray={gray}
                                selectionMode
                                selected={selection.has(photo.id)}
                                onToggle={() => toggle(photo.id)}
                            />
                        ))}
                    </div>
                </>
            ) : (
                <>
                    <div
                        className="text-xs"
                        style={{ color: "var(--app-hint)" }}
                    >
                        Нажмите на фото — редактор. Перетащите за квадратик внизу —
                        новый порядок.
                    </div>
                    <DndContext
                        sensors={sensors}
                        collisionDetection={closestCenter}
                        onDragStart={() => {
                            tg?.disableVerticalSwipes?.();
                            tg?.HapticFeedback?.selectionChanged();
                        }}
                        onDragEnd={({ active, over }) => {
                            tg?.enableVerticalSwipes?.();
                            if (over && active.id !== over.id)
                                reorder(String(active.id), String(over.id));
                        }}
                        onDragCancel={() => tg?.enableVerticalSwipes?.()}
                    >
                        <SortableContext
                            items={ids}
                            strategy={rectSortingStrategy}
                        >
                            <div className="grid grid-cols-3 gap-2">
                                {state.photos.map((photo, index) => (
                                    <SortableTile
                                        key={photo.id}
                                        photo={photo}
                                        index={index}
                                        gray={gray}
                                        onOpen={() => onOpenEditor(photo.id)}
                                    />
                                ))}
                                <label
                                    className="flex aspect-square w-full cursor-pointer items-center justify-center rounded-lg border-2 border-dashed text-2xl"
                                    style={{
                                        borderColor: "var(--app-separator)",
                                        color: "var(--app-hint)",
                                    }}
                                >
                                    +{fileInput}
                                </label>
                            </div>
                        </SortableContext>
                    </DndContext>
                </>
            )}
        </div>
    );
}
