# Como ligar o Vasoquant 1000 ao computador

> **Uso exclusivo em pesquisa.** Software não regularizado na ANVISA como dispositivo médico
> (RDC 657/2022); não se destina a diagnóstico nem a decisão clínica. Projeto independente,
> sem vínculo com a ELCAT GmbH.

*English summary at the end.*

O aparelho exporta os exames por uma porta serial RS-232, como se enviasse para uma
impressora serial. O D-PPG Manager ocupa o lugar dessa impressora. Há duas formas de fazer
os bytes chegarem ao computador:

| Forma | O que é preciso | Quando usar |
|-------|-----------------|-------------|
| **Cabo serial (USB)** | um adaptador USB–RS-232 | computador ao lado do aparelho; é a mais simples |
| **Rede (WiFi / TCP)** | um conversor serial–rede (WiFi ou cabo) | computador longe do aparelho, ou mais de um computador |

Na tela **Capturar** escolhe-se a forma na caixa à esquerda da seção *Conexão*.

## A porta serial do aparelho

| Parâmetro | Valor |
|-----------|-------|
| Velocidade | 9600 baud |
| Bits de dados | 8 |
| Paridade | nenhuma |
| **Bits de parada** | **2** |
| Controle de fluxo | nenhum |

Os dois bits de parada (configuração "8N2") são o ponto que mais dá erro: quase todo
equipamento vem de fábrica em 8N1.

## O que trafega

1. Ligado e ocioso, o aparelho envia o byte `0x10` (DLE) cerca de uma vez por segundo,
   procurando a "impressora".
2. O programa responde `0x06` (ACK).
3. Quando o operador manda exportar o exame, o aparelho transmite cada curva: rótulo do
   canal, amostras de 16 bits a 4 Hz e um bloco de parâmetros.
4. O programa responde ACK e o aparelho volta ao passo 1.

Duas consequências práticas:

- **Dá para saber se a ligação está certa sem exportar nada.** Poucos segundos depois de
  conectar, a tela mostra *"Conectado - aparelho detectado"*: chegou o primeiro DLE.
  Se aparecer *"Conectado - sem sinal do aparelho"*, o computador abriu a porta (ou a rede)
  mas nenhum byte veio do aparelho: o problema está no cabo ou na configuração serial.
- **A ligação precisa ser transparente.** O aparelho só deve receber o que o programa envia.
  Conversores de rede costumam ter funções que injetam bytes por conta própria (pacote de
  registro, *heartbeat*, mensagem de boas-vindas, eco); todas precisam estar desligadas.

## Forma 1: cabo serial (USB)

1. Ligue o adaptador USB–RS-232 na porta serial do aparelho, com o mesmo cabo que o ligava
   ao computador ou à impressora original, e na USB do computador.
2. No D-PPG Manager, abra **Capturar**, escolha **Cabo serial (USB)**, clique em
   **Atualizar** e selecione a porta:
   - macOS: `/dev/cu.usbserial-…` ou `/dev/cu.usbmodem…`
   - Windows: `COM3`, `COM4`…
   - Linux: `/dev/ttyUSB0` (o usuário precisa estar no grupo `dialout`)
3. Clique em **Conectar**. Velocidade e 8N2 são ajustados pelo programa.

Se a porta não aparecer na lista, o adaptador pode precisar do driver do fabricante.
A conexão por cabo foi verificada só com uma porta serial simulada, ainda não com o
aparelho: se usar, conte como foi em https://github.com/alexandreamato/dppg/issues.

Se o aparelho não for detectado, o mais provável é o cabo. Uma porta RS-232 só conversa com
outra quando o pino de transmissão de um lado chega ao de recepção do outro. O adaptador
USB tem a mesma pinagem de uma porta de computador; portanto o cabo que funcionava entre o
aparelho e um computador funciona com o adaptador. Com outro cabo, pode ser preciso um
adaptador *null modem* (que cruza transmissão e recepção).

## Forma 2: rede (conversor serial–WiFi)

O conversor fica ao lado do aparelho, ligado à porta serial dele, e entra na rede do
consultório. O computador conecta por TCP no endereço do conversor.

```
Vasoquant 1000 ──RS-232── conversor serial–rede ──WiFi/cabo── rede local ── computador
                           (servidor TCP)                                  (D-PPG Manager)
```

### Configuração do conversor

| Item | Valor |
|------|-------|
| Serial | 9600 baud, 8 bits, sem paridade, **2 bits de parada**, sem controle de fluxo |
| Modo de trabalho | **servidor TCP** (*TCP Server*), transparente |
| Porta TCP local | 1100 (pode ser outra; informe a mesma no programa) |
| Endereço IP | fixo, na faixa da rede local (ex.: 192.168.0.234) |
| Registro, *heartbeat*, eco, boas-vindas | desligados |
| Empacotamento | padrão do conversor (o programa remonta os blocos que chegam em pedaços) |

Use IP fixo (ou reserva no roteador): se o endereço mudar, o programa não acha mais o
conversor. No D-PPG Manager, abra **Capturar**, escolha **Rede (WiFi / TCP)**, informe IP e
porta e clique em **Conectar**. O endereço que funcionou fica salvo, e nas vezes seguintes
a tela conecta sozinha.

### Montagem usada pelo autor

- Conversor **TGY Cyber WS1C** (documentação: https://www.tgycyber.com/pt-BR/docs/ws1c),
  em modo servidor TCP, IP 192.168.0.234, porta 1100, serial 9600 8N2.
- É a ligação com que este programa foi desenvolvido e é usado.

### Outros conversores

Qualquer conversor serial–rede que ofereça modo servidor TCP transparente e permita dois
bits de parada deve servir. **As alternativas abaixo não foram testadas pelo autor com o
aparelho**; estão aqui como ponto de partida.

Um Raspberry Pi (ou qualquer computador com Linux) com adaptador USB–RS-232 faz o mesmo
papel:

```bash
# socat: porta TCP 1100 <-> serial 9600 8N2 (cstopb=1 liga os dois bits de parada)
socat TCP-LISTEN:1100,reuseaddr,fork \
      FILE:/dev/ttyUSB0,b9600,cs8,cstopb=1,parenb=0,raw,echo=0
```

```yaml
# ser2net (versão 4, /etc/ser2net.yaml)
connection: &vasoquant
  accepter: tcp,1100
  connector: serialdev,/dev/ttyUSB0,9600n82,local
```

## Diagnóstico

| O que a tela mostra | Causa provável | O que fazer |
|---------------------|----------------|-------------|
| *Erro: timed out* ou *connection refused* (rede) | IP ou porta errados; conversor desligado ou fora da rede; conversor em modo cliente | conferir o IP (`ping`), a porta e o modo servidor TCP |
| *Conectado - sem sinal do aparelho* | aparelho desligado; cabo sem cruzamento; conversor sem alimentação no lado serial | conferir o cabo; testar com adaptador *null modem* |
| Conecta, detecta, mas os blocos chegam corrompidos ou não chegam | serial em 8N1, velocidade errada, controle de fluxo ligado | ajustar para 9600, 8N2, sem controle de fluxo |
| O aparelho para de responder depois de conectar | conversor enviando bytes próprios (registro, *heartbeat*) | desligar essas funções; desligar e ligar o aparelho |
| Bloco chega, mas *"sem metadados"* | a transmissão foi cortada antes do fim | repetir a exportação; ver se a rede está estável |
| Porta serial não aparece na lista | driver do adaptador; no Linux, falta de permissão | instalar o driver; `sudo usermod -aG dialout $USER` |

O **Log de Comunicação** da tela de captura mostra cada bloco recebido, com o canal, o
número de amostras e o número do exame no aparelho.

## English summary

The device exports exams through an RS-232 port as if to a serial printer: **9600 baud, 8
data bits, no parity, 2 stop bits, no flow control**. Idle, it sends `0x10` about once a
second; the software answers `0x06`, and does so again after each exported curve.

Two ways to connect, chosen on the capture screen:

- **Serial cable (USB)**: a USB-to-RS-232 adapter on the device's serial port, using the
  cable that connected it to a computer. Pick the port and press *Conectar*; the software
  sets 9600 8N2 itself.
- **Network (WiFi / TCP)**: a serial-to-network bridge next to the device, configured as a
  transparent **TCP server** (the author uses a TGY Cyber WS1C at port 1100) with the serial
  settings above and every feature that injects bytes (registration packet, heartbeat,
  echo) turned off. Give the bridge a fixed IP address.

A few seconds after connecting, the screen shows *"aparelho detectado"* (device detected)
when the first polling byte arrives. *"sem sinal do aparelho"* (no signal) means the port or
socket opened but nothing came from the device: check the cable (a null-modem adapter may be
needed) and the two stop bits. The `socat` and `ser2net` examples above have not been tested
by the author with the device.
