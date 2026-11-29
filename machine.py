import logging
import sys
from enum import Enum

from isa import Opcode, from_bytes, opcode_to_binary

logger = logging.getLogger(__name__)


class State(Enum):
    FETCH = "FETCH"
    T1 = "T1"
    T2 = "T2"
    T3 = "T3"
    STOP = "STOP"
    FAULT = "FAULT"


class DataPath:
    input_buffer = None

    def __init__(self, memory_size: int, binary_code: bytes | bytearray) -> None:
        assert memory_size > 0, "memory size should be non-zero"
        self.memory_size = memory_size
        self.memory = bytearray(memory_size)
        self.memory[: len(binary_code)] = binary_code
        self.last_mem_access: tuple[str, int, int, int] | None = None
        self.sp = 0x8000
        self.a = 0
        self.b = 0
        self.t: int | None = None
        self.output_buffer: list[int] = []
        self.receive_ready = False
        self.receive_byte: int | None = None

    def read_bytes(self, size: int, addr: int) -> bytearray:
        raw = self.memory[addr: addr + size]
        value = int.from_bytes(raw, "little")
        self.last_mem_access = ("R", addr, size, value)
        return raw

    def read(self, size: int, addr: int, signed: bool = False) -> int:
        return int.from_bytes(
            self.read_bytes(size, addr), byteorder="little", signed=signed
        )

    def write(self, size: int, addr: int, data: int | None) -> None:
        if data is None:
            raise TypeError("Cannot write an uninitialized value")

        raw = (data & 0xFFFFFFFF).to_bytes(4, "little")[:size]
        self.memory[addr: addr + size] = raw
        self.last_mem_access = ("W", addr, size, int.from_bytes(raw, "little"))

    def receive_input(self, byte: int) -> None:
        self.receive_ready = True
        self.receive_byte = byte


class ControlUnit:
    def __init__(self, data_path: DataPath) -> None:
        self.program_counter = 4
        self.data_path = data_path
        self._tick = 0
        self.IR: bytearray | None = None
        self.is_int = False
        self.SPC = 0
        self.state = State.FETCH

    def tick(self):
        self._tick += 1

    def current_tick(self):
        return self._tick

    def process_next_tick(self):
        if self.state == State.STOP or self.state == State.FAULT:
            raise StopIteration()

        self.data_path.last_mem_access = None

        if self.state == State.FETCH:
            if self.is_int == 0 and self.data_path.receive_ready:
                self.SPC = self.program_counter
                self.is_int = True
                self.program_counter = self.data_path.read(4, 0)
                self.tick()
                return
            self.IR = self.data_path.read_bytes(4, self.program_counter)
            self.program_counter += 4
            self.next_state()
            self.tick()
            return
        assert self.IR is not None
        instr = from_bytes(self.IR)[0]
        opcode = instr["opcode"]
        if opcode is Opcode.HALT:
            self.state = State.STOP
            self.tick()
            return

        if opcode is Opcode.PUSHI:
            if self.state == State.T1:
                arg = instr["arg"]
                self.data_path.write(4, self.data_path.sp, arg)
                self.data_path.sp += 4
                self.state = State.FETCH
                self.tick()
                return
            else:
                raise ValueError("illegal state")

        if opcode is Opcode.DROP:
            if self.state == State.T1:
                self.data_path.sp -= 4
                self.state = State.FETCH
                self.tick()
                return
            else:
                raise ValueError("illegal state")

        if opcode is Opcode.LEA:
            if self.state == State.T1:
                arg = instr["arg"]
                off = self.data_path.sp + arg
                self.data_path.write(4, self.data_path.sp, off)
                self.data_path.sp += 4
                self.state = State.FETCH
                self.tick()
                return
            else:
                raise ValueError("illegal state")

        if opcode is Opcode.LDW:
            if self.state == State.T1:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 4)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.t = self.data_path.read(4, self.data_path.a)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.write(4, self.data_path.sp - 4, self.data_path.t)
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.LDB:
            if self.state == State.T1:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 4)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.t = self.data_path.read(1, self.data_path.a)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.write(4, self.data_path.sp - 4, self.data_path.t)
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.STW:
            if self.state == State.T1:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 4)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.t = self.data_path.read(4, self.data_path.sp - 8)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.write(4, self.data_path.a, self.data_path.t)
                self.data_path.sp -= 4
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.STB:
            if self.state == State.T1:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 4)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.t = self.data_path.read(4, self.data_path.sp - 8)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.write(1, self.data_path.a, self.data_path.t)
                self.data_path.sp -= 4
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.ADD:
            if self.state == State.T1:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 8, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.sp -= 4
                self.data_path.write(
                    4, self.data_path.sp - 4, (self.data_path.a + self.data_path.b)
                )
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.SUB:
            if self.state == State.T1:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 8, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.sp -= 4
                self.data_path.write(
                    4, self.data_path.sp - 4, (self.data_path.a - self.data_path.b)
                )
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.MUL:
            if self.state == State.T1:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 8, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.sp -= 4
                self.data_path.write(
                    4, self.data_path.sp - 4, (self.data_path.a * self.data_path.b)
                )
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.DIV:
            if self.state == State.T1:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 8, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.sp -= 4
                result = (
                    int(self.data_path.a / self.data_path.b)
                    if self.data_path.b != 0
                    else 0
                )
                self.data_path.write(4, self.data_path.sp - 4, result)
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.MOD:
            if self.state == State.T1:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 8, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.sp -= 4
                result = (
                    self.data_path.a % self.data_path.b if self.data_path.b != 0 else 0
                )
                self.data_path.write(4, self.data_path.sp - 4, result)
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.EQ:
            if self.state == State.T1:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 8, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.sp -= 4
                self.data_path.write(
                    4, self.data_path.sp - 4, (self.data_path.a == self.data_path.b)
                )
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.SLT:
            if self.state == State.T1:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 8, True)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.sp -= 4
                self.data_path.write(
                    4, self.data_path.sp - 4, (self.data_path.a < self.data_path.b)
                )
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.ULT:
            if self.state == State.T1:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4, False)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 8, False)
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.sp -= 4
                self.data_path.write(
                    4, self.data_path.sp - 4, (self.data_path.a < self.data_path.b)
                )
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.JMP and self.state == State.T1:
            arg = instr["arg"]
            self.program_counter = arg
            self.state = State.FETCH
            self.tick()
            return

        if opcode is Opcode.JZ:
            if self.state == State.T1:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 4)
                self.data_path.sp -= 4
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                if self.data_path.a == 0:
                    arg = instr["arg"]
                    self.program_counter = arg
                self.state = State.FETCH
                self.tick()
                return

        if opcode is Opcode.CALL and self.state == State.T1:
            arg = instr["arg"]
            self.data_path.write(4, self.data_path.sp, self.program_counter)
            self.data_path.sp += 4
            self.program_counter = arg
            self.state = State.FETCH
            self.tick()
            return

        if opcode is Opcode.RET:
            if self.state == State.T1:
                self.data_path.t = self.data_path.read(4, self.data_path.sp - 4)
                self.data_path.sp -= 4
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.b = self.data_path.read(4, self.data_path.sp - 4)
                arg = instr["arg"]
                self.data_path.sp += arg
                self.next_state()
                self.tick()
                return
            if self.state == State.T3:
                self.data_path.write(4, self.data_path.sp - 4, self.data_path.t)
                self.program_counter = self.data_path.b
                self.next_state()
                self.tick()
                return

        if opcode is Opcode.IN:
            if self.state == State.T1:
                if self.data_path.receive_ready == 1:
                    self.data_path.t = self.data_path.receive_byte
                    self.data_path.receive_ready = False
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                self.data_path.write(4, self.data_path.sp, self.data_path.t)
                self.data_path.sp += 4
                self.state = State.FETCH
                self.tick()
                return

        if opcode is Opcode.OUT:
            if self.state == State.T1:
                self.data_path.a = self.data_path.read(4, self.data_path.sp - 4)
                self.next_state()
                self.tick()
                return
            if self.state == State.T2:
                byte = self.data_path.a & 0xFF
                self.data_path.output_buffer.append(byte)
                self.state = State.FETCH
                self.tick()
                return

        if opcode is Opcode.IRET and self.state == State.T1:
            self.program_counter = self.SPC
            self.is_int = False
            self.state = State.FETCH
            self.tick()
            return

    def next_state(self):
        if self.state == State.FETCH:
            self.state = State.T1
            return
        elif self.state == State.T1:
            self.state = State.T2
            return
        elif self.state == State.T2:
            self.state = State.T3
            return
        elif self.state == State.T3:
            self.state = State.FETCH
            return

    def __repr__(self):
        pc = self.program_counter
        access = self.data_path.last_mem_access
        mem = "—"

        if access is not None:
            op, addr, size, value = access
            mem = f"{op}{size * 8:<2} {addr:#06x} 0x{value:0{size * 2}X}"

        state_repr = (
            f"TICK: {self._tick:5} PC: {pc:6}/{pc:#06x} "
            f"MEM: {mem:<23} SP: {self.data_path.sp:5} "
            f"STATE: {self.state:14} INT: {str(self.is_int):<5}"
        )

        if self.IR is None:
            return state_repr.rstrip()
        instr = from_bytes(self.IR)[0]
        opcode = instr["opcode"]
        instr_repr = str(opcode)

        if "arg" in instr:
            instr_repr += " {}".format(instr["arg"])

        instr_hex = (
            f"{opcode_to_binary[opcode] << 24 | (instr.get('arg', 0) & 0x00FFFFFF):08X}"
        )
        if (
            self.state == State.FETCH
            or self.state == State.STOP
            or self.state == State.FAULT
        ):
            instr_repr = ""
            instr_hex = ""
        return f"{state_repr} {instr_repr:<19} [{instr_hex}]"


def simulation(binary_code, input_tokens, memory_size, limit):
    data_path = DataPath(memory_size, binary_code)
    control_unit = ControlUnit(data_path)

    logger.debug("%s", control_unit)
    try:
        while control_unit._tick < limit:
            if input_tokens and control_unit._tick == input_tokens[0][0]:
                data_path.receive_input(ord(input_tokens[0][1]))
                input_tokens.pop(0)
            control_unit.process_next_tick()
            logger.debug("%s", control_unit)
    except EOFError:
        logger.warning("Input buffer is empty!")
    except StopIteration:
        pass
    output = data_path.output_buffer
    if control_unit._tick >= limit:
        logger.warning("Limit exceeded!")
    logger.info("output_buffer: %s", output)
    return output, control_unit.current_tick()


def main(code_file, input_file):
    logging.basicConfig(level=logging.DEBUG, format="%(message)s")
    with open(code_file, "rb") as file:
        binary_code = file.read()

    input_tokens = []
    with open(input_file, encoding="utf-8") as file:
        for line in file:
            fields = line.split()
            if fields:
                tick, token = fields
                value = 256 if token == "EOF" else int(token, 16)
                input_tokens.append((int(tick), chr(value)))

    output, ticks = simulation(
        binary_code,
        input_tokens=input_tokens,
        memory_size=0x10000,
        limit=20000,
    )
    print("ticks:", ticks)
    return output, ticks


if __name__ == "__main__":
    logging.getLogger().setLevel(logging.DEBUG)
    assert len(sys.argv) == 3, "Wrong arguments: machine.py <code_file> <input_file>"
    _, code_file, input_file = sys.argv
    main(code_file, input_file)
