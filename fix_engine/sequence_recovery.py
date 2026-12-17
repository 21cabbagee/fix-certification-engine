"""FIX sequence-number tracking, gap detection, ResendRequest (35=2), and PossDupFlag (43=Y) recovery."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .protocol import ADMIN_MSG_TYPES, ParsedFixMessage, build_fix_message, parse_fix_message, utc_timestamp


@dataclass
class StoredOutboundMessage:
    seq_num: int
    msg_type: str
    sending_time: str
    raw_soh: str
    body_tags: List[Tuple[int, str]]
    begin_string: str
    sender_comp_id: str
    target_comp_id: str
    appl_ver_id: Optional[str] = None


@dataclass
class SequenceCheckOutcome:
    action: str  # 'PROCESS', 'GAP_DETECTED', 'DUPLICATE_IGNORED', 'STALE_REJECT_LOGOUT', 'GAP_FILL_APPLIED', 'RESET_APPLIED'
    expected_seq: int
    received_seq: int
    resend_begin: Optional[int] = None
    resend_end: Optional[int] = None
    new_expected_seq: Optional[int] = None
    details: str = ""


class SequenceRecoveryManager:
    """Manages inbound/outbound FIX sequence numbers, message store, and gap recovery."""

    def __init__(self) -> None:
        self.expected_in_seq: int = 1
        self.next_out_seq: int = 1
        self.outbound_store: Dict[int, StoredOutboundMessage] = {}
        self.processed_dup_seqs: set[int] = set()
        self.pending_resend_range: Optional[Tuple[int, int]] = None

    def reset(self) -> None:
        self.expected_in_seq = 1
        self.next_out_seq = 1
        self.outbound_store.clear()
        self.processed_dup_seqs.clear()
        self.pending_resend_range = None

    def allocate_out_seq(self) -> int:
        seq = self.next_out_seq
        self.next_out_seq += 1
        return seq

    def store_outbound(
        self,
        seq_num: int,
        msg_type: str,
        sending_time: str,
        raw_soh: str,
        body_tags: List[Tuple[int, str]],
        begin_string: str,
        sender_comp_id: str,
        target_comp_id: str,
        appl_ver_id: Optional[str] = None,
    ) -> None:
        self.outbound_store[seq_num] = StoredOutboundMessage(
            seq_num=seq_num,
            msg_type=msg_type,
            sending_time=sending_time,
            raw_soh=raw_soh,
            body_tags=body_tags,
            begin_string=begin_string,
            sender_comp_id=sender_comp_id,
            target_comp_id=target_comp_id,
            appl_ver_id=appl_ver_id,
        )

    def evaluate_inbound(self, parsed: ParsedFixMessage) -> SequenceCheckOutcome:
        """Evaluate inbound MsgSeqNum (34) per FIX 4.4 / FIXT.1.1 recovery rules."""
        seq = parsed.msg_seq_num
        if seq is None:
            return SequenceCheckOutcome(
                action="STALE_REJECT_LOGOUT",
                expected_seq=self.expected_in_seq,
                received_seq=0,
                details="Missing or non-integer MsgSeqNum (34)",
            )

        poss_dup = parsed.tag_map.get(43) == "Y"

        # Logon with ResetSeqNumFlag (141=Y) resets expected sequence to 1
        if parsed.msg_type == "A" and parsed.tag_map.get(141) == "Y":
            self.expected_in_seq = 1
            self.processed_dup_seqs.clear()

        # SequenceReset (35=4) handling
        if parsed.msg_type == "4":
            gap_fill = parsed.tag_map.get(123) == "Y"
            try:
                new_seq = int(parsed.tag_map.get(36, "0"))
            except ValueError:
                new_seq = 0
            if new_seq <= self.expected_in_seq and not gap_fill:
                return SequenceCheckOutcome(
                    action="STALE_REJECT_LOGOUT",
                    expected_seq=self.expected_in_seq,
                    received_seq=seq,
                    details=f"SequenceReset NewSeqNo={new_seq} must be > expected {self.expected_in_seq}",
                )
            if not gap_fill:
                # Hard reset mode (123=N or omitted)
                old_exp = self.expected_in_seq
                self.expected_in_seq = new_seq
                return SequenceCheckOutcome(
                    action="RESET_APPLIED",
                    expected_seq=old_exp,
                    received_seq=seq,
                    new_expected_seq=new_seq,
                    details=f"SequenceReset-Reset applied: expected seq advanced {old_exp} -> {new_seq}",
                )
            if seq == self.expected_in_seq or (poss_dup and seq >= self.expected_in_seq):
                old_exp = self.expected_in_seq
                self.expected_in_seq = max(self.expected_in_seq, new_seq)
                return SequenceCheckOutcome(
                    action="GAP_FILL_APPLIED",
                    expected_seq=old_exp,
                    received_seq=seq,
                    new_expected_seq=self.expected_in_seq,
                    details=f"SequenceReset-GapFill applied: {old_exp} -> {self.expected_in_seq}",
                )

        if seq == self.expected_in_seq:
            self.expected_in_seq += 1
            if self.pending_resend_range and self.expected_in_seq > self.pending_resend_range[1] and self.pending_resend_range[1] != 0:
                self.pending_resend_range = None
            return SequenceCheckOutcome(
                action="PROCESS",
                expected_seq=seq,
                received_seq=seq,
                new_expected_seq=self.expected_in_seq,
                details="In-sequence message",
            )

        if seq > self.expected_in_seq:
            # Gap detected!
            begin_seq = self.expected_in_seq
            end_seq = 0  # 0 means infinity (all messages from BeginSeqNo onward)
            self.pending_resend_range = (begin_seq, seq - 1)
            return SequenceCheckOutcome(
                action="GAP_DETECTED",
                expected_seq=self.expected_in_seq,
                received_seq=seq,
                resend_begin=begin_seq,
                resend_end=end_seq,
                details=f"Sequence gap detected: expected {self.expected_in_seq}, received {seq}; ResendRequest(35=2) {begin_seq}-0",
            )

        # seq < self.expected_in_seq
        if poss_dup:
            if seq in self.processed_dup_seqs:
                return SequenceCheckOutcome(
                    action="DUPLICATE_IGNORED",
                    expected_seq=self.expected_in_seq,
                    received_seq=seq,
                    details=f"PossDupFlag=Y duplicate seq {seq} ignored idempotently",
                )
            self.processed_dup_seqs.add(seq)
            return SequenceCheckOutcome(
                action="DUPLICATE_IGNORED",
                expected_seq=self.expected_in_seq,
                received_seq=seq,
                details=f"PossDupFlag=Y stale seq {seq} acknowledged without re-execution",
            )

        return SequenceCheckOutcome(
            action="STALE_REJECT_LOGOUT",
            expected_seq=self.expected_in_seq,
            received_seq=seq,
            details=f"MsgSeqNum too low: expecting {self.expected_in_seq} but received {seq} without PossDupFlag=Y",
        )

    def build_resend_replay(
        self,
        begin_seq_no: int,
        end_seq_no: int,
        begin_string: str,
        sender_comp_id: str,
        target_comp_id: str,
        appl_ver_id: Optional[str] = None,
    ) -> List[str]:
        """Generate replay messages for a ResendRequest (35=2) using PossDupFlag=Y and SequenceReset-GapFill."""
        max_stored = max(self.outbound_store.keys(), default=self.next_out_seq - 1)
        effective_end = max_stored if end_seq_no == 0 else min(end_seq_no, max_stored)
        if begin_seq_no > effective_end:
            return []

        replayed: List[str] = []
        gap_start: Optional[int] = None

        for seq in range(begin_seq_no, effective_end + 1):
            stored = self.outbound_store.get(seq)
            if stored is None or stored.msg_type in ADMIN_MSG_TYPES:
                if gap_start is None:
                    gap_start = seq
                continue

            # Flush any preceding admin/missing gap via SequenceReset-GapFill (35=4, 123=Y)
            if gap_start is not None:
                gap_msg = build_fix_message(
                    begin_string=begin_string,
                    msg_type="4",
                    sender_comp_id=sender_comp_id,
                    target_comp_id=target_comp_id,
                    msg_seq_num=gap_start,
                    body_tags=[(123, "Y"), (36, str(seq))],
                    poss_dup_flag="Y",
                    orig_sending_time=utc_timestamp(),
                )
                replayed.append(gap_msg)
                gap_start = None

            dup_msg = build_fix_message(
                begin_string=stored.begin_string,
                msg_type=stored.msg_type,
                sender_comp_id=stored.sender_comp_id,
                target_comp_id=stored.target_comp_id,
                msg_seq_num=stored.seq_num,
                body_tags=stored.body_tags,
                poss_dup_flag="Y",
                orig_sending_time=stored.sending_time,
                appl_ver_id=stored.appl_ver_id or appl_ver_id,
            )
            replayed.append(dup_msg)

        if gap_start is not None:
            gap_msg = build_fix_message(
                begin_string=begin_string,
                msg_type="4",
                sender_comp_id=sender_comp_id,
                target_comp_id=target_comp_id,
                msg_seq_num=gap_start,
                body_tags=[(123, "Y"), (36, str(effective_end + 1))],
                poss_dup_flag="Y",
                orig_sending_time=utc_timestamp(),
            )
            replayed.append(gap_msg)

        return replayed
