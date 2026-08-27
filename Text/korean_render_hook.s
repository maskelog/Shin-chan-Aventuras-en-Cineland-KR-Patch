.syntax unified
.thumb
.arch armv4t

.global KoreanDialogueGlyphDma
.type KoreanDialogueGlyphDma, %function
.thumb_func
KoreanDialogueGlyphDma:
    pop  {r0}
    push {r2}
    lsls r2, r3, #17
    bpl  legacy_glyph

    @ Marker bit 14 is not part of the combined-font glyph index.
    lsls r0, r3, #18
    lsrs r0, r0, #18
    lsls r0, r0, #6
    ldr  r1, =0x09000000
    adds r0, r0, r1
    str  r0, [r5]
    str  r4, [r5, #4]
    ldr  r0, =0x80000020
    str  r0, [r5, #8]
    ldr  r0, [r5, #8]
    adds r4, #0x40
    ldr  r2, =0x0800A07D
    mov  r12, r2
    pop  {r2}
    bx   r12

legacy_glyph:
    @ Replay 0x08009FD8-0x08009FE2, overwritten by the absolute-jump stub.
    movs r1, r3
    movs r6, #0xE0
    lsls r6, r6, #4
    ands r1, r6
    lsrs r1, r1, #9
    ldrh r0, [r0, #16]
    ldr  r2, =0x08009FE5
    mov  r12, r2
    pop  {r2}
    bx   r12

.size KoreanDialogueGlyphDma, .-KoreanDialogueGlyphDma
